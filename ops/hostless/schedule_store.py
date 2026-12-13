"""Durable source leases and bounded completed-result spool.

All SQL values are bound. Production uses the existing locked PostgreSQL
session; SQLite is only a deterministic, disposable test implementation.
Archive acknowledgements, never collection completion, advance checkpoints.
"""
import hashlib
import json
import math
import os
import struct
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from source_health import DZEN_PARSE_FAILURES, update, SKIPPED, request_group

MAX_RESULT = 8 * 1024**2
MAX_SPOOL = 48 * 1024**2
ASSEMBLY_PAGE = 16
LIVE_SOCIAL_PLATFORMS = frozenset({'facebook','instagram','tiktok','vk','x'})
_CLAIM_HEALTH = ('last_success_at','last_post_published_at','last_new_post_at',
                 'collector_status','url','last_checked_at','host_cooldown_until','free_probe_until')
_FAST_PLATFORMS = ('telegram','youtube','rss','reddit','gdelt','mailru','rutube','max','yandex')
_BROWSER_PLATFORMS = ('facebook','threads','vk','ok','whatsapp')
_YANDEX_SPACING = 1


def scheduling_class(source):
    value=source.get('scheduling_class')
    if value in {'fast','regular','browser'}:return value
    if source['platform'] in _FAST_PLATFORMS:return 'fast'
    if source['platform'] in _BROWSER_PLATFORMS:return 'browser'
    return 'regular'


def stamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp() if value else 0.0


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def recently_productive(health, now, *, dated_only):
    published=stamp(health.get('last_post_published_at'))
    if not dated_only:
        published=max(published,stamp(health.get('last_new_post_at')))
    success=stamp(health.get('last_success_at'))
    return bool(success and published and 0<=now-success<=86400 and 0<=now-published<=86400
                and health.get('collector_status') in {'ok','no_new_posts','no_public_posts'})


def collection_requested(row, now):
    """One operator request, consumed by an acknowledged collection attempt."""
    try:
        value = json.loads(row['source']).get('collection_requested_at')
        if not isinstance(value, str):return False
        requested = stamp(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return row['last_completed_at'] < requested <= now


def _primary_batch_size(source):
    """Mirror run.primary_groups eligibility for the live cloud browser lane."""
    platform=source['platform']
    if (platform not in ('facebook','vk') or source.get('resolve_archived_publisher')
            or os.getenv('ARGUS_CLOUD_PROVIDERS')!='1'
            or not any(os.getenv(key,'').strip() for key in ('ARGUS_APIFY_TOKEN','ARGUS_SOURCE_ACTOR_TOKEN'))):
        return 1
    from apify_catalog import _adapter
    from cloud_provider_chain import actor_id,applies,batch_size,platform_mode
    from run import _skip_local_browser
    if (_skip_local_browser(platform) and applies(source) and platform_mode(platform)=='primary'
            and _adapter(platform,actor_id(platform)) is not None):
        return max(1,min(12,batch_size()))
    return 1


def dzen_layout_retry(source, health):
    """Recognize only an old, deterministic parser backoff in a verified cursor."""
    # A pre-upgrade redirect had no destination classification. Recheck
    # once with the new reader. Its login / challenge status then owns the hold.
    if (health.get('collector_status') not in DZEN_PARSE_FAILURES | {'http_302','redirect_unverified'} or
            health.get('host_cooldown_until') or health.get('retry_after') or
            any(k in source for k in ('control_retry_delay','control_retry_limit','control_interval'))):
        return None
    when=health.get('last_checked_at')
    runs=health.get('consecutive_errors')
    attempt=health.get('engines',{}).get('yandex_public',{})
    if health['collector_status']=='redirect_unverified' and attempt.get('last_error_type'):
        return None  # The new reader has already evaluated this redirect.
    if (not when or type(runs) is not int or runs<1 or attempt.get('last_checked_at')!=when or
            attempt.get('last_status')!=health['collector_status']):
        return None
    # Previous versions used exponential backoff with stable jitter. Leave
    # any other deadline (including a longer Retry-After) completely intact.
    checked=datetime.fromisoformat(when.replace('Z','+00:00'))
    fraction=int.from_bytes(hashlib.sha256((source['url']+when).encode()).digest()[:2],'big')/65535
    expected=checked+timedelta(minutes=min(7*24*60,15*2**min(runs,10)*(1+0.1*fraction)))
    if stamp(health.get('next_check_at'))==expected.timestamp():
        return (checked.timestamp()+300,source['id'],checked.timestamp(),expected.timestamp())


def social_parser_retry(source, health):
    """Repair only an exact legacy local backoff on the same public URL.

    An operator interval, server delay, login wall or unknown provider response
    is never interpreted as a local scheduling bug.
    """
    from source_health import PROVIDER_DEFERRED, TRANSIENT_SOCIAL
    retryable=PROVIDER_DEFERRED | TRANSIENT_SOCIAL
    if (source.get('platform') not in LIVE_SOCIAL_PLATFORMS
            or source.get('resolve_archived_publisher') or source.get('is_private')
            or any(k in source for k in ('control_interval','control_retry_limit','control_retry_delay'))
            or health.get('url')!=source.get('url') or health.get('free_probe_until')
            or health.get('retry_after') or health.get('host_cooldown_until')
            or health.get('collector_status') not in retryable):
        return None
    runs=health.get('consecutive_errors')
    checked=health.get('last_checked_at')
    if type(runs) is not int or runs<1 or not checked:return None
    engines=health.get('engines')
    if not isinstance(engines,dict) or not all(isinstance(a,dict) for a in engines.values()):return None
    recent=[a.get('last_status') for a in engines.values() if a.get('last_checked_at')==checked]
    if not recent or set(recent)-retryable-{'no_public_posts','no_new_posts','not_applicable','skipped'}:
        return None
    start=datetime.fromisoformat(checked.replace('Z','+00:00'))
    if not start.tzinfo:return None
    fraction=int.from_bytes(hashlib.sha256((source['url']+checked).encode()).digest()[:2],'big')/65535
    minutes=min(7*24*60,15*2**min(runs,10))
    deadline=(start+timedelta(minutes=min(7*24*60,minutes*(1+0.1*fraction)))).timestamp()
    if stamp(health.get('next_check_at'))==deadline:
        return (start.timestamp()+300,source['id'],start.timestamp(),deadline)


def repaired_timeout_retry(row, now):
    """An operator may retry one exact timeout after repairing its cause."""
    try:
        source=json.loads(row['source']); health=json.loads(row['health'])
        request=source.get('repaired_timeout_retry',{})
        return (health.get('url')==source['url'] and health.get('collector_status')=='timeout' and
                stamp(health.get('last_checked_at')) > 0 and
                request.get('failed_check_at')==health.get('last_checked_at') and
                row['last_completed_at'] < stamp(request.get('requested_at')) <= now and
                stamp(health.get('host_cooldown_until')) <= now)
    except (TypeError,ValueError,AttributeError,OverflowError):
        return False


class ResultSpoolChanged(ValueError):
    """The bounded spool snapshot could not be read back intact."""


class ScheduleStore:
    def __init__(self, connection, *, sqlite=False, initialize=True):
        self.db, self.sqlite = connection, sqlite
        self.changed_cycles = set()
        if sqlite:
            connection.create_function('argus_sha256_hex',1,lambda raw: hashlib.sha256(raw.encode('utf-8')).hexdigest(),
                                       deterministic=True)
        if not initialize:return
        self.execute('''CREATE TABLE IF NOT EXISTS runtime_schedule (
            id TEXT PRIMARY KEY, source TEXT NOT NULL, health TEXT NOT NULL,
            next_check_at DOUBLE PRECISION NOT NULL, last_attempt_at DOUBLE PRECISION NOT NULL DEFAULT 0,
            last_reserved_at DOUBLE PRECISION NOT NULL DEFAULT 0,
            last_completed_at DOUBLE PRECISION NOT NULL DEFAULT 0,
            priority INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL,
            lease_until DOUBLE PRECISION NOT NULL DEFAULT 0, lease_token TEXT,
            latency DOUBLE PRECISION NOT NULL DEFAULT 10, failures INTEGER NOT NULL DEFAULT 0)''')
        self.execute('''CREATE TABLE IF NOT EXISTS runtime_results (
            source_id TEXT PRIMARY KEY, token TEXT NOT NULL, payload TEXT NOT NULL,
            bytes INTEGER NOT NULL, created_at DOUBLE PRECISION NOT NULL)''')
        self.execute('CREATE INDEX IF NOT EXISTS runtime_result_assembly_order ON runtime_results(created_at,source_id)')
        self.execute('CREATE INDEX IF NOT EXISTS runtime_due ON runtime_schedule(enabled,next_check_at,lease_until)')
        self.execute('''CREATE TABLE IF NOT EXISTS runtime_dead_letters (
            source_id TEXT PRIMARY KEY, category TEXT NOT NULL, failures INTEGER NOT NULL,
            last_failed_at DOUBLE PRECISION NOT NULL)''')
        self.execute('''CREATE TABLE IF NOT EXISTS runtime_circuits (
            group_key TEXT PRIMARY KEY, until_at DOUBLE PRECISION NOT NULL,
            failures INTEGER NOT NULL, updated_at DOUBLE PRECISION NOT NULL)''')
        from check_metrics import initialize
        initialize(self.execute,time.time())
        self.execute('CREATE TABLE IF NOT EXISTS runtime_reader_pacing (group_key TEXT PRIMARY KEY,finished_at DOUBLE PRECISION NOT NULL,reserved_at DOUBLE PRECISION NOT NULL DEFAULT 0)')
        # Persistent Apify spend ledger (survives Hostless restarts).
        from apify_budget_store import ensure_schema
        ensure_schema(self, sqlite=sqlite)

    def record_check(self, row, token, checked):
        from check_metrics import record
        record(self.execute, row, token, checked)
        if checked > 0 and row.get('status') not in SKIPPED:
            # A slow child can stage a receipt after its window was published.
            # Invalidations after a rolled-back transaction only trigger a read.
            end = math.ceil(checked / 300) * 300
            # The following window also uses this receipt for its leading gap.
            self.changed_cycles.update((end, end + 300))

    def execute(self, sql, args=()):
        return self.db.execute(sql if self.sqlite else sql.replace('?', '%s'), args)

    def transaction(self):
        return self.db if self.sqlite else self.db.transaction()

    def _time_key(self, column):
        # PostgreSQL text-mode floats can round on read when extra_float_digits=0.
        return column if self.sqlite else f"encode(float8send({column}),'hex')"

    def _time_from_key(self, value):
        return value if self.sqlite else struct.unpack('!d',bytes.fromhex(value))[0]

    def sync(self, catalog, state, enabled):
        from source_origin import profile_rank
        from yandex_address import publisher_url
        health = state.get('incremental_polling', {})
        with self.transaction():
            self.execute('UPDATE runtime_schedule SET enabled=0')
            sources=catalog['sources']
            for offset in range(0,len(sources),128):
                batch=sources[offset:offset+128];ids=[s['id'] for s in batch]
                marks=','.join('?' for _ in ids)
                completed_key=self._time_key('last_completed_at')
                existing={r['id']:r for r in self.execute(f'SELECT id,source,failures,lease_token,{completed_key} AS completed_key FROM runtime_schedule WHERE id IN ('+marks+')',ids).fetchall()}
                pending={r['source_id'] for r in self.execute('SELECT source_id FROM runtime_results WHERE source_id IN ('+marks+')',ids).fetchall()}
                inserts=[];updates=[];intervals=[];restored=[];layout_retries=[]
                for source in batch:
                    old=existing.get(source['id']);current=health.get(source['id'],{})
                    if current.get('url')!=source['url']:current={}
                    # Old private catalogs can restore the retired newsroom. Leave
                    # its archive identity intact without issuing any more leases.
                    active=int(source.get('enabled',True) and source['platform'] in enabled
                               and (source['platform']!='yandex' or publisher_url(source['url']) is not None))
                    # Keep explicit operator choices (including zero) and the
                    # exact source JSON used by the integrity check in claim.
                    if active and source['id'] not in pending:
                        retry=None
                        if source['platform']=='yandex':retry=dzen_layout_retry(source,current)
                        elif source['platform'] in LIVE_SOCIAL_PLATFORMS:
                            retry=social_parser_retry(source,current)
                        if retry:layout_retries.append(retry)
                    configured=source['priority'] if 'priority' in source else profile_rank(source)
                    priority=max(-10,min(10,int(configured)))
                    if old is None:
                        inserts.append((source['id'],json.dumps(source),json.dumps(current),stamp(current.get('next_check_at')),active,stamp(current.get('last_checked_at')),priority))
                        continue
                    previous=json.loads(old['source']);changed=previous['url']!=source['url']
                    completed=self._time_from_key(old['completed_key'])
                    updates.append((json.dumps(source),active,priority,source['id']))
                    if not old['failures'] and not old['lease_token'] and previous.get('control_interval')!=source.get('control_interval'):
                        intervals.append((completed+source.get('control_interval',300),source['id']))
                    if source['id'] not in pending and not old['lease_token'] and (changed or stamp(current.get('last_checked_at'))>completed):
                        restored.append((json.dumps(current),stamp(current.get('next_check_at')),stamp(current.get('last_checked_at')),stamp(current.get('last_checked_at')),source['id']))
                operations=[
                    ('INSERT INTO runtime_schedule(id,source,health,next_check_at,enabled,last_completed_at,priority) VALUES(?,?,?,?,?,?,?)',inserts),
                    ('UPDATE runtime_schedule SET source=?,enabled=?,priority=? WHERE id=?',updates),
                    ('UPDATE runtime_schedule SET next_check_at=? WHERE id=?',intervals),
                    ('UPDATE runtime_schedule SET health=?,next_check_at=?,last_completed_at=?,last_attempt_at=? WHERE id=?',restored),
                    ('''UPDATE runtime_schedule SET next_check_at=? WHERE id=? AND enabled=1
                        AND last_completed_at=? AND next_check_at=? AND lease_token IS NULL
                        AND id NOT IN (SELECT source_id FROM runtime_results)''',layout_retries)]
                cursor=self.db.cursor()
                try:
                    for query,values in operations:
                        if values:cursor.executemany(query if self.sqlite else query.replace('?','%s'),values)
                finally:cursor.close()

    def resume_free_readers(self,now,platforms):
        """Only the free provider that actually returned an unproven empty page may
        retry early. Preserve the old deadline for native and paid requests."""
        if not platforms:return 0
        expr=lambda field: f"json_extract(health,'$.{field}')" if self.sqlite else f"health::jsonb->>'{field}'"
        allowed={'collection_failed','no_public_posts','unsupported_embed','not_configured',
                 'actor_not_configured','budget_exhausted','usd_budget_exhausted','usage_unavailable',
                 'source_interval','not_applicable','skipped'}
        marks=','.join('?' for _ in platforms)
        due_key=self._time_key('next_check_at')
        rows=self.execute(f"""SELECT id,source,{due_key} AS due_key,{expr('engines')} AS engines,
            {expr('last_checked_at')} AS checked,{expr('host_cooldown_until')} AS host_hold
            FROM runtime_schedule WHERE enabled=1 AND failures>0 AND next_check_at>? AND lease_token IS NULL
            AND {self._platform_sql()} IN ({marks}) AND {expr('collector_status')}='collection_failed'
            AND {expr('free_probe_until')} IS NULL AND id NOT IN (SELECT source_id FROM runtime_results)""",
            [now+300,*sorted(platforms)]).fetchall()
        count=0
        with self.transaction():
            for row in rows:
                source=json.loads(row['source'])
                if ('control_retry_delay' in source or 'control_retry_limit' in source or
                        stamp(row['host_hold'])>now or source.get('resolve_archived_publisher')):continue
                recent={key:value.get('last_status') for key,value in json.loads(row['engines'] or '{}').items()
                        if value.get('last_checked_at')==row['checked']}
                if recent.get('crawlee_cloud')!='no_public_posts' or set(recent.values())-allowed:continue
                # A stable stagger prevents a restart from issuing a simultaneous catalog sweep.
                offset=int.from_bytes(hashlib.sha256(row['id'].encode()).digest()[:2],'big')%300
                new_due=max(now+offset,stamp(row['checked'])+300)
                deadline=self._time_from_key(row['due_key'])
                # PostgreSQL's float-to-JSON conversion also uses extra_float_digits.
                hold=deadline if self.sqlite else repr(deadline)
                modify=("json_set(health,'$.free_probe_until',?)" if self.sqlite else
                        "jsonb_set(health::jsonb,'{free_probe_until}',CAST(? AS jsonb))::text")
                changed=self.execute(f"""UPDATE runtime_schedule SET health={modify},next_check_at=?
                    WHERE id=? AND enabled=1 AND {due_key}=? AND lease_token IS NULL
                    AND id NOT IN (SELECT source_id FROM runtime_results)""",
                    (hold,new_due,row['id'],row['due_key']))
                count+=changed.rowcount
        return count

    def release_abandoned(self):
        # Called only after acquiring the archive-wide session lock: the prior
        # supervisor cannot still be a writer. Durable results remain reserved.
        self.execute('''UPDATE runtime_schedule SET lease_token=NULL,lease_until=0
            WHERE id NOT IN (SELECT source_id FROM runtime_results)''')

    def release_sources(self,sources):
        # A finished child must never release a sibling lane's live lease.
        with self.transaction():
            for source in sources:
                self.execute('''UPDATE runtime_schedule SET lease_token=NULL,lease_until=0
                    WHERE id=? AND lease_token=? AND id NOT IN (SELECT source_id FROM runtime_results)''',
                    (source['id'],source['_lease_token']))

    def renew_sources(self,sources,until):
        with self.transaction():
            for source in sources:
                self.execute('''UPDATE runtime_schedule SET lease_until=? WHERE id=? AND lease_token=?''',
                             (until,source['id'],source['_lease_token']))

    def _platform_sql(self,column='source'):
        return f"json_extract({column},'$.platform')" if self.sqlite else f"{column}::jsonb->>'platform'"

    def _claim_health_sql(self):
        if not self.sqlite:
            # Decode the large health document once per eligible row. The
            # eight projected values retain their JSON types, including null.
            columns=','.join(f'{key} jsonb' for key in _CLAIM_HEALTH)
            return ('(SELECT row_to_json(fields)::text FROM jsonb_to_record(health::jsonb) '
                    f'AS fields({columns}))')
        values=[]
        for key in _CLAIM_HEALTH:
            values.extend((f"'{key}'",f"json_extract(health,'$.{key}')"))
        return 'json_object('+','.join(values)+')'

    def claim(self, now, *, limit=32, lease_seconds=600,classes=None,platforms=None,exclude_platforms=(),pace=False,allowed_sources=None,public_profile=False,telegram_batch=False,profile_if_first=()):
        # Only the exclusive Telegram child can space additional starts inside
        # its own Admission gate. Other callers retain cross-process spacing.
        if telegram_batch and not (pace and classes=={'fast'} and platforms=={'telegram'}
                                   and 1<=limit<=3 and allowed_sources is None and not public_profile):
            raise ValueError('invalid_telegram_batch')
        # Reserve the worst-case result size BEFORE starting a source. A Drive
        # outage cannot overfill SQL while an admitted child finishes its work.
        capacity=self.execute('''SELECT COUNT(*) AS n,
            (SELECT COALESCE(SUM(bytes),0) FROM runtime_results) AS used_bytes
            FROM runtime_schedule WHERE lease_until>?
            AND id NOT IN (SELECT source_id FROM runtime_results)''',(now,)).fetchone()
        limit=min(limit,max(0,(MAX_SPOOL-capacity['used_bytes'])//MAX_RESULT-capacity['n']))
        if not limit:return []
        platform_sql=self._platform_sql()
        filters=[]
        params=[now,'%"repaired_timeout_retry"%',now]
        for matches,operator in ((platforms,'IN'),(exclude_platforms,'NOT IN')):
            if matches:
                filters.append(f" AND {platform_sql} {operator} ("+','.join('?' for _ in matches)+')')
                params.extend(sorted(matches))
        if classes is not None:
            # Match scheduling_class before transferring source and health JSON.
            # A valid per-source override takes precedence over platform defaults.
            selected=sorted({'fast','regular','browser'}.intersection(classes))
            if not selected:return []
            override=("json_extract(source,'$.scheduling_class')" if self.sqlite else
                      "source::jsonb->>'scheduling_class'")
            def marks(values):return ','.join('?' for _ in values)
            filters.append(f""" AND (CASE
                WHEN {override} IN ('fast','regular','browser') THEN {override}
                WHEN {platform_sql} IN ({marks(_FAST_PLATFORMS)}) THEN 'fast'
                WHEN {platform_sql} IN ({marks(_BROWSER_PLATFORMS)}) THEN 'browser'
                ELSE 'regular' END) IN ({marks(selected)})""")
            params.extend((*_FAST_PLATFORMS,*_BROWSER_PLATFORMS,*selected))
        # Exact source configuration integrity and all scheduling policy remain
        # with the original Python checks; SQL only pre-filters known lanes.
        rows = self.execute(f"""SELECT id,source,{self._claim_health_sql()} AS health,
            next_check_at,last_reserved_at,last_completed_at,priority,latency
            FROM runtime_schedule WHERE enabled=1
            AND (next_check_at<=? OR source LIKE ?)
            AND lease_until<=? AND id NOT IN (SELECT source_id FROM runtime_results)
            {''.join(filters)}
            ORDER BY priority DESC, last_reserved_at, next_check_at, id""",params).fetchall()
        sources={row['id']:json.loads(row['source']) for row in rows}
        rows=[row for row in rows if (row['next_check_at']<=now or repaired_timeout_retry(row,now))
              and (classes is None or scheduling_class(sources[row['id']]) in classes)
              and (platforms is None or sources[row['id']]['platform'] in platforms)
              and sources[row['id']]['platform'] not in exclude_platforms
              and (allowed_sources is None or allowed_sources.get(row['id']) == sources[row['id']])]
        if public_profile:
            # Only due, registered public profiles. Never consume free-probe leases.
            from brightdata_profiles import prepare
            eligible=[]
            for row in rows:
                source=sources[row['id']]
                if source.get('resolve_archived_publisher') or (json.loads(row['health']).get('free_probe_until') or 0)>now:
                    continue
                try:prepare(source,1)
                except ValueError:continue
                eligible.append(row)
            rows=eligible
        if not rows:return []
        # Priority grants a bounded head start, never permanent precedence over
        # an older eligible reservation. Stored Retry-After/circuits still gate
        # eligibility above/below; no deadline is shortened by this ordering.
        rows.sort(key=lambda row: (max(row['last_reserved_at'],row['next_check_at'])
                                   - 30*max(-10,min(10,row['priority'])),row['id']))
        # Requests reorder only eligible work. Leases, retry deadlines, shared
        # circuits and acknowledgement remain authoritative, including retries.
        rows = sorted(rows, key=lambda row: not collection_requested(row, now))
        # Give each platform a live turn before draining its discovery backlog.
        # Prefer an overdue, recently successful publisher for that single turn;
        # the rest of the batch still rotates oldest-first through ALL sources.
        # Eligibility/cooldowns above and circuits below remain authoritative.
        circuits={r['group_key']:r for r in self.execute('SELECT group_key,until_at,failures FROM runtime_circuits').fetchall()}
        reader_pacing={}
        if any(sources[r['id']]['platform']=='yandex' for r in rows):
            # A held origin cannot take the platform's only place ahead of
            # other fast readers. Respect pre-upgrade platform holds.
            reader_pacing.update(dict.fromkeys(('yandex','yandex.ru','dzen.ru')))
            for entry in self.execute("""SELECT group_key,reserved_at,finished_at FROM runtime_reader_pacing
                    WHERE group_key IN ('yandex','yandex.ru','dzen.ru')""").fetchall():
                reader_pacing[entry['group_key']]=entry
            held={host for host,last in reader_pacing.items()
                  if (host in circuits and circuits[host]['until_at']>now)
                  or (pace and last and now<last['reserved_at']+_YANDEX_SPACING)}
            if held:
                rows=[r for r in rows if sources[r['id']]['platform']!='yandex'
                      or ('yandex' not in held and request_group(sources[r['id']]) not in held)]
        groups = {}
        for row in rows:
            platform=sources[row['id']]['platform']
            groups.setdefault(platform,[]).append(row)
        first=[];live_remainder=[]
        resume=set()
        for platform,candidates in groups.items():
            scarce_social=limit<=len(groups) and platform in LIVE_SOCIAL_PLATFORMS
            live=[]
            if scarce_social or limit>len(groups):
                live=[row for row in candidates
                      if recently_productive(json.loads(row['health']),now,dated_only=scarce_social)]
            requested=[row for row in candidates if collection_requested(row, now)]
            focus=[row for row in candidates if row['priority']>=8] if platform in {
                'facebook','instagram','x','vk','telegram'} else []
            overdue=[row for row in candidates
                     if max(row['last_reserved_at'],row['next_check_at'])<=now-300]
            # When a platform can afford only one reader, alternate an aged
            # source with its fresh publisher. Persistent reservation times
            # survive restart; admitting a live peer must not consume every
            # turn while older eligible work waits forever.
            last_turn=max(row['last_reserved_at'] for row in candidates)
            last_live=max((row['last_reserved_at'] for row in live),default=-1)
            aged=overdue if live and last_live>=last_turn else []
            if (focus or (scarce_social and live)) and overdue and not requested:
                # The last reader can still be leased or waiting for its next check.
                # Its durable reservation decides the next turn even after a restart.
                previous=self.execute(f"""SELECT priority,{self._claim_health_sql()} AS health FROM runtime_schedule
                    WHERE enabled=1 AND last_reserved_at=(SELECT reserved_at FROM runtime_reader_pacing
                        WHERE group_key=?) AND {self._platform_sql()}=? ORDER BY id LIMIT 1""",
                    (platform,platform)).fetchone()
                aged=[]
                if focus:
                    # An overdue ordinary source gets the turn following a
                    # priority reservation, even while that lease is active.
                    if previous and previous['priority']>=8:
                        aged=[row for row in overdue if row['priority']<8]
                elif previous is None or recently_productive(json.loads(previous['health']),now,dated_only=True):
                    live_ids={row['id'] for row in live}
                    aged=[row for row in overdue if row['id'] not in live_ids]
            picked=(requested or aged or focus or live or candidates)[0]
            # Only break ties in a native lane. No new source, lease, earlier
            # deadline, cloud-provider slot or bootstrap reservation is added.
            signals = os.getenv('ARGUS_NEXTBROWSER_DIR')
            if (signals and platform in ('instagram', 'x') and not public_profile
                    and allowed_sources is None and not (requested or aged or focus or live)
                    and os.getenv('ARGUS_CLOUD_PROVIDERS') == '0'):
                from nextbrowser_signals import preferred
                picked = preferred(signals, platform, now, candidates, sources) or picked
            if platform=='rss' and not requested and allowed_sources is None:
                # Share the first RSS slot between editorial indexes and feeds.
                # Look at recent reservations including in-flight work. An index
                # that found no embeds must not monopolise or lose every turn.
                from syndication_feed import INDEXES, belongs
                desks=[r for r in candidates if belongs(sources[r['id']])]
                feeds=[r for r in candidates if r['id'] not in INDEXES]
                if desks and feeds:
                    recent=self.execute(f"""SELECT id FROM runtime_schedule WHERE enabled=1
                        AND {platform_sql}=? AND last_reserved_at>0
                        ORDER BY last_reserved_at DESC,id LIMIT 3""",('rss',)).fetchall()
                    if not any(r['id'] in INDEXES for r in recent):
                        picked=desks[0]
                    elif picked['id'] in INDEXES:
                        picked=feeds[0]
            if public_profile and not requested:
                # Prefer established public newsrooms for a scarce provider slot.
                # Native rotation and all eligibility and circuit gates are unchanged.
                newsroom={'24tvua','hromadske.ua','hromadskeua','dsns_ukraine','sesu_ua',
                          'suspilne.news','suspilne_news','ukrinform','ukrpravda_news','tsn.ua','tsnua'}
                preferred=[r for r in candidates if
                    urlsplit(sources[r['id']]['url']).path.strip('/').lower() in newsroom]
                if preferred and not (focus or aged) and (int(now//1800)%7!=0 or not live):
                    picked=preferred[0]
            if public_profile:
                # A pending ticket is GET-only even in the dedicated profile
                # slot. Expiry between selection and startup cannot turn it
                # into a new submission. Keep an operator request first.
                from brightdata_live import pending
                key=os.getenv('ARGUS_BRIGHTDATA_KEY','').strip()
                eligible=[picked] if requested else candidates
                ticket=next((r for r in eligible if pending(sources[r['id']],key)),None)
                if ticket is not None:
                    picked=ticket
                    resume.add(ticket['id'])
            first.append(picked)
            if live and picked['id']!=live[0]['id']:
                live_remainder.append(live[0])
        if len(first)>1:
            # A single-platform lane already has its first choice. For mixed
            # lanes, transfer only one reservation timestamp per platform; a
            # recently leased (not currently due) peer must still count.
            platform_sql=self._platform_sql()
            platform_reserved={r['platform']:max(0,r['last_reserved_at']) for r in self.execute(f'''
                SELECT {platform_sql} AS platform, MAX(last_reserved_at) AS last_reserved_at
                FROM runtime_schedule WHERE enabled=1 GROUP BY 1''').fetchall()}
            first.sort(key=lambda row:(not collection_requested(row,now),
                platform_reserved.get(sources[row['id']]['platform'],0)-30*max(-10,min(10,row['priority'])),row['id']))
        reserved={row['id'] for row in first}
        live_ids={row['id'] for row in live_remainder}
        rest=live_remainder+[row for row in rows if row['id'] not in reserved|live_ids]
        # A normal live slot can finish a pending snapshot without waiting
        # for the much slower allowance for new submissions. Isolate that
        # profile in its own child. All normal due/lease/circuit gates apply.
        if (classes in ({'regular'},{'browser'}) and not public_profile
                and os.getenv('ARGUS_CLOUD_PROVIDERS')=='1'):
            key=os.getenv('ARGUS_BRIGHTDATA_KEY','').strip()
            if key:
                from brightdata_live import PENDING,pending
                from cloud_provider_chain import applies
                if PENDING.is_dir():
                    resume={row['id'] for row in rows
                            if sources[row['id']]['platform'] in ('facebook','instagram','x')
                            and not sources[row['id']].get('resolve_archived_publisher')
                            and not (json.loads(row['health']).get('free_probe_until') or 0)>now
                            and applies(sources[row['id']]) and pending(sources[row['id']],key)}
        chosen=[]; estimated=0.0; browser_count=0; platform_seconds={}
        probed=set()
        free_counts={}
        free_batch_size=None
        primary_batches={}
        order=first+rest
        if resume:
            order.sort(key=lambda row:(not collection_requested(row,now),row['id'] not in resume))
        for row in order:
            if len(chosen)>=limit:break
            source=sources[row['id']]
            if row['id'] in resume and chosen:continue
            platform=source['platform']
            group_key=request_group(source)
            spacing={'instagram':2,'telegram':1,'youtube':1,'facebook':1,'threads':3,'tiktok':2,'vk':2,'ok':2,'x':2,'max':1,'rutube':1,'yandex':_YANDEX_SPACING}.get(platform,0)
            if spacing and group_key not in reader_pacing:
                reader_pacing[group_key]=self.execute(
                    'SELECT reserved_at,finished_at FROM runtime_reader_pacing WHERE group_key=?',(group_key,)).fetchone()
            last=reader_pacing.get(group_key) if spacing else None
            # Instagram finished spacing kept short so 628 due sources rotate.
            within_batch=telegram_batch and platform=='telegram' and group_key in probed
            if last and ((pace and not within_batch and now<last['reserved_at']+spacing)
                         or (source['platform']=='instagram' and now<last['finished_at']+2)):continue
            circuit=circuits.get(group_key)
            if circuit and (circuit['until_at']>now or (circuit['failures']>=3 and group_key in probed)):continue
            browser=source['platform'] in {'facebook','threads','vk','ok','whatsapp'}
            # Native browser contexts stay capped at 3. Cloud Actor batches may
            # reserve more browser-class sources in one claim without local Playwright.
            browser_cap=3
            if os.getenv('ARGUS_CLOUD_PROVIDERS')=='1':
                raw=os.getenv('ARGUS_CLOUD_ACTOR_BATCH_SIZE')
                try:browser_cap=max(3, min(12, int(raw) if raw is not None else 12))
                except ValueError:browser_cap=12
            if browser and browser_count>=browser_cap: continue
            cost=max(1,min(60,row['latency']))
            # Platform admission limits apply even with spare global slots.
            # Reserve their pacing cost before filling a batch; otherwise a
            # large Instagram catalogue spends most leases on deferred jobs.
            platform=source['platform']
            pacing={'instagram':3,'telegram':1,'youtube':1,'tiktok':3,'threads':3,
                    'facebook':1,'vk':2,'ok':2,'x':3,'max':1,'rutube':1,'yandex':_YANDEX_SPACING}.get(platform,0)
            hold=json.loads(row['health']).get('free_probe_until') or 0
            # An ordinary scan may see the first eligible profile seconds after
            # a dedicated scan found none. Reuse only the winning first lease.
            # No reordering, second lease, mixed credentials or faster start.
            profile_turn=False
            if (not chosen and platform in profile_if_first and row['id'] not in resume
                    and not public_profile and allowed_sources is None and not telegram_batch
                    and not source.get('resolve_archived_publisher') and hold<=now
                    and (not last or now>=last['reserved_at']+spacing)):
                from brightdata_profiles import prepare
                from cloud_provider_chain import applies
                if applies(source):
                    try:
                        prepare(source,1)
                        profile_turn=True
                    except ValueError:
                        pass
            free_batch=hold>now and platform in ('facebook','instagram') and not pace
            primary=None
            if free_batch:
                if free_batch_size is None:
                    from cloud_provider_chain import batch_size
                    free_batch_size=max(1,min(12,batch_size()))
                # These leases share the actual single free request in run.free_groups.
                # Cost a new request at each batch boundary and keep all spool reservations.
                if free_counts.get(platform,0)%free_batch_size:
                    cost=1
                    pacing=0
            elif not pace and classes=={'browser'} and (size:=_primary_batch_size(source))>1:
                # The child measures each receipt from the same batch start.
                # Budget its slowest member once plus a second per extra receipt.
                # Advance only on a winning lease, never across batch boundaries.
                count,peak=primary_batches.get(platform,(0,0))
                primary=(count+1,max(cost,peak)) if count+1<size else (0,0)
                if count:
                    cost=1+max(0,cost-peak)
                    pacing=0
            group=group_key if pacing or free_batch or primary is not None else urlsplit(source['url']).hostname
            platform_budget=200 if platform in ('telegram','youtube') else 100
            if platform_seconds.get(group,0)+cost+pacing>platform_budget and group in platform_seconds:continue
            if len(chosen)>=8 and estimated+cost>500: continue
            token=uuid.uuid4().hex
            # Compare-and-set is the reservation. Another claimant can select
            # the same candidate but cannot obtain the same live lease.
            with self.transaction():
                result=self.execute('''UPDATE runtime_schedule SET lease_token=?,lease_until=?,last_reserved_at=?
                    WHERE id=? AND enabled=1 AND lease_until<=? AND next_check_at<=?
                    AND id NOT IN (SELECT source_id FROM runtime_results)''',
                    (token,now+lease_seconds,now,row['id'],now,
                     max(now,row['next_check_at']) if repaired_timeout_retry(row,now) else now))
            if result.rowcount:
                leased={**source,'_lease_token':token}
                leased.pop('_profile_turn',None)
                if profile_turn:
                    leased['_profile_turn']=True
                    limit=1
                if free_batch:free_counts[platform]=free_counts.get(platform,0)+1
                if primary is not None:primary_batches[platform]=primary
                if row['id'] in resume:
                    leased['_snapshot_only']=True
                    limit=1
                if hold>now:leased['_free_probe_until']=hold
                chosen.append(leased)
                if spacing:
                    self.execute('''INSERT INTO runtime_reader_pacing(group_key,finished_at,reserved_at) VALUES(?,0,?)
                        ON CONFLICT(group_key) DO UPDATE SET reserved_at=excluded.reserved_at''',(group_key,now))
                    reader_pacing[group_key]={'finished_at':last['finished_at'] if last else 0,'reserved_at':now}
                estimated+=cost;browser_count+=int(browser)
                platform_seconds[group]=platform_seconds.get(group,0)+cost+pacing
                probed.add(group_key)
        return chosen

    def stage(self, payload, now):
        """Return True only for a newly durable result; False for an exact retry."""
        row=payload['record']; sid=row['source_id']; token=payload['token']
        posts=payload.get('posts')
        if not isinstance(posts,list) or any(not isinstance(p,dict) or any(not isinstance(p.get(k),str)
                for k in ('canonical_key','platform','post_url','text','observed_at')) for p in posts):
            raise ValueError('invalid_source_posts')
        if set(row.get('canonical_keys',[]))!={p['canonical_key'] for p in posts}:
            raise ValueError('source_post_manifest_mismatch')
        raw=json.dumps(payload,ensure_ascii=False,separators=(',',':'),allow_nan=False)
        size=len(raw.encode())
        if size>MAX_RESULT: raise ValueError('source_result_too_large')
        with self.transaction():
            lock='' if self.sqlite else ' FOR SHARE'
            existing=self.execute('SELECT token FROM runtime_results WHERE source_id=?'+lock,(sid,)).fetchone()
            if existing:
                if existing['token']==token:
                    # Only bind the payload for an actual retry with the same
                    # token. The comparison is on encoded bytes, not JSON or
                    # database text-collation equivalence.
                    if self.sqlite:
                        same_token='CAST(token AS BLOB)=CAST(? AS BLOB)'
                        same_payload='CAST(payload AS BLOB)=CAST(? AS BLOB)'
                    else:
                        same_token="convert_to(token,'UTF8')=convert_to(?,'UTF8')"
                        same_payload="convert_to(payload,'UTF8')=convert_to(?,'UTF8')"
                    exact=self.execute(f'''SELECT 1 AS identical FROM runtime_results
                        WHERE source_id=? AND {same_token} AND {same_payload}''',(sid,token,raw)).fetchone()
                    if exact is not None:return False
                raise ValueError('source_result_conflict')
            source=self.execute('SELECT source,lease_token,lease_until FROM runtime_schedule WHERE id=?',(sid,)).fetchone()
            if not source or source['lease_token']!=token or source['lease_until']<=now:raise ValueError('expired_source_lease')
            if json.loads(source['source'])['url']!=row['url']:raise ValueError('source_url_changed')
            if self.spool_bytes()+size>MAX_SPOOL:raise ValueError('result_spool_full')
            self.execute('INSERT INTO runtime_results VALUES(?,?,?,?,?)',(sid,token,raw,size,now))
            self.record_check(row,token,stamp(row.get('checked_at')) or now)
            self.observe_circuit(json.loads(source['source']),row,now)
            if row['platform']=='instagram' and row['status'] not in SKIPPED:
                self.execute('''INSERT INTO runtime_reader_pacing(group_key,finished_at) VALUES(?,?) ON CONFLICT(group_key)
                    DO UPDATE SET finished_at=excluded.finished_at''',('instagram',now))
            if row.get('started_at'):
                self.execute('UPDATE runtime_schedule SET last_attempt_at=? WHERE id=?',(stamp(row['started_at']),sid))

        return True

    def observe_circuit(self,source,record,now):
        # Quota and transient origin failures apply to sibling sources too.
        # Auth/robots failures remain source-specific and never disable a platform.
        key=request_group(source);status=record['status']
        old=self.execute('SELECT failures,updated_at,until_at FROM runtime_circuits WHERE group_key=?',(key,)).fetchone()
        transient=status in {'timeout','network_error','dns_error','connection_reset','http_502','http_503','http_504'}
        limited=status in {'http_429','rate_limited','gateway_rate_limited'}
        if not transient and not limited:
            if status in {'ok','no_new_posts','no_public_posts'} and old:
                # A success cannot shorten an explicitly active Retry-After.
                self.execute('UPDATE runtime_circuits SET failures=0 WHERE group_key=?',(key,))
            return
        failures=1+(old['failures'] if old and now-old['updated_at']<600 else 0)
        until=max(stamp(record.get('retry_after')),now+60 if limited else now+min(300,15*2**min(failures-3,4)) if failures>=3 else now)
        if old:until=max(until,old['until_at'])
        self.execute('''INSERT INTO runtime_circuits VALUES(?,?,?,?) ON CONFLICT(group_key)
            DO UPDATE SET until_at=excluded.until_at,failures=excluded.failures,updated_at=excluded.updated_at''',
            (key,until,failures,now))

    def _pending_metadata(self, after):
        """Bounded FIFO metadata; JSON bodies for held rows stay on the server."""
        if self.sqlite:
            created='p.created_at'
            digest='argus_sha256_hex(p.payload)'
            marked="""instr(p.payload,'"bootstrap_stage_only"')>0"""
            bootstrap="""json_object('marked',json_extract(p.payload,'$.record.bootstrap_stage_only'),
                    'staged_url',json_extract(p.payload,'$.record.url'),'enabled',s.enabled,
                    'current_url',json_extract(s.source,'$.url'))"""
        else:
            created=self._time_key('p.created_at')+' AS created_bits'
            digest="encode(sha256(convert_to(p.payload,'UTF8')),'hex')"
            marked="""strpos(p.payload,'"bootstrap_stage_only"')>0"""
            bootstrap="""jsonb_build_object('marked',p.payload::jsonb->'record'->'bootstrap_stage_only',
                    'staged_url',p.payload::jsonb->'record'->>'url','enabled',s.enabled,
                    'current_url',s.source::jsonb->>'url')::text"""
        resume='WHERE (created_at,source_id)>(?,?)' if after is not None else ''
        args=(*after,ASSEMBLY_PAGE) if after is not None else (ASSEMBLY_PAGE,)
        rows=self.execute(f"""WITH page AS (
                SELECT source_id,token,bytes,created_at,payload FROM runtime_results
                {resume} ORDER BY created_at,source_id LIMIT ?)
            SELECT p.source_id,p.token,p.bytes,{created},{digest} AS payload_sha256,
                CASE WHEN {marked} THEN {bootstrap} ELSE NULL END AS bootstrap
            FROM page p LEFT JOIN runtime_schedule s ON s.id=p.source_id
            ORDER BY p.created_at,p.source_id""",args).fetchall()
        if self.sqlite:return rows
        for row in rows:
            row['created_at']=self._time_from_key(row.pop('created_bits'))
        return rows

    def pending(self,max_bytes=16*1024**2):
        result=[];size=0;after=None
        while True:
            page=self._pending_metadata(after)
            if not page:break
            selected=[];stop=False
            for row in page:
                # Preserve original FIFO cap, including its first-item exception
                # and the cap check before skipping a held later item.
                if (result or selected) and size+row['bytes']>max_bytes:
                    stop=True
                    break
                bootstrap=json.loads(row['bootstrap']) if row['bootstrap'] is not None else None
                if bootstrap and bootstrap['marked'] and (not bootstrap['enabled']
                        or bootstrap['current_url']!=bootstrap['staged_url']):
                    continue
                selected.append(row)
                size+=row['bytes']
            if selected:
                marks=','.join('(?,?,?)' for _ in selected)
                identity=('source_id','token','bytes')
                byte_length=('length(CAST(payload AS BLOB))' if self.sqlite
                             else "octet_length(convert_to(payload,'UTF8'))")
                args=tuple(row[key] for row in selected for key in identity)
                bodies={row['source_id']:row for row in self.execute(f"""
                    SELECT source_id,payload FROM runtime_results
                    WHERE (source_id,token,bytes) IN ({marks}) AND {byte_length}=bytes""",args).fetchall()}
                for row in selected:
                    body=bodies.get(row['source_id'])
                    if body is None:
                        # The owned SQL session normally excludes this. Never
                        # assemble a different lease or body after the bounded read.
                        raise ResultSpoolChanged('result_spool_changed_during_assembly')
                    raw=body['payload'].encode('utf-8')
                    if len(raw)!=row['bytes'] or hashlib.sha256(raw).hexdigest()!=row['payload_sha256']:
                        raise ResultSpoolChanged('result_spool_payload_integrity_failed')
                    result.append(json.loads(body['payload']))
            if stop or len(page)<ASSEMBLY_PAGE:break
            last=page[-1]
            after=last['created_at'],last['source_id']
        return result

    def quarantine(self,source,category,now):
        # A bounded failure ledger (one row/source), never a successful cursor.
        # Retrying from the last archive checkpoint is safe after partial loss.
        with self.transaction():
            from source_health import update
            old=self.execute('SELECT health FROM runtime_schedule WHERE id=?',(source['id'],)).fetchone()
            previous=json.loads(old['health']) if old else {}
            rejected={'source_id':source['id'],'platform':source['platform'],'url':source['url'],
                'status':category,'checked_at':iso(now),'new_keys':[],'canonical_keys':[],
                'attempts':[{'tool':'result_transport','status':category,'posts':0}],'seconds':0,
                'remaining_ranges':previous.get('remaining_ranges')}
            health=update(previous,rejected,target_seconds=300)
            next_check=max(now+3600,stamp(health.get('next_check_at')))
            health['next_check_at']=iso(next_check)
            self.execute('''INSERT INTO runtime_dead_letters VALUES(?,?,1,?) ON CONFLICT(source_id)
                DO UPDATE SET category=excluded.category, failures=runtime_dead_letters.failures+1,
                last_failed_at=excluded.last_failed_at''',(source['id'],category,now))
            self.execute('''UPDATE runtime_schedule SET lease_token=NULL,lease_until=0,next_check_at=?,failures=failures+1,health=?
                WHERE id=? AND lease_token=?''',(next_check,json.dumps(health),source['id'],source['_lease_token']))

    def spool_bytes(self):
        return self.execute('SELECT COALESCE(SUM(bytes),0) AS n FROM runtime_results').fetchone()['n']

    def record_insertions(self, platforms):
        """Bound parameters and account for every durable ID once, inside ACK."""
        chunk=[]
        def insert():
            values=','.join('(?,?,?)' for _ in chunk)
            self.execute('INSERT INTO runtime_inserted_posts VALUES '+values+
                         ' ON CONFLICT(id) DO NOTHING',tuple(v for row in chunk for v in row))
            chunk.clear()
        for platform,rows in platforms.items():
            for sid,archived_at in rows.items():
                if not archived_at:continue
                chunk.append((sid,platform,stamp(archived_at)))
                if len(chunk)==128:insert()
        if chunk:insert()

    def acknowledge(self, report):
        # Keep the caller's single transaction and verified Drive readback.
        # Only read compact scheduler state, never retrieve the result bodies.
        tokens=report.get('lease_tokens',{})
        rows=[r for r in report['sources'] if tokens.get(r['source_id'])]
        if len({r['source_id'] for r in rows})!=len(rows):
            raise ValueError('ack_lease_mismatch')
        for start in range(0,len(rows),32):
            self._acknowledge_chunk(rows[start:start+32],tokens)

    def _acknowledge_chunk(self,rows,tokens):
        from check_metrics import check_values,CHECK_UPSERT
        ids=tuple(r['source_id'] for r in rows)
        lock='' if self.sqlite else ' FOR UPDATE OF s,r'
        placeholders=','.join('?' for _ in ids)
        held={r['id']:r for r in self.execute(f"""
            SELECT s.id,s.source,s.health,s.last_completed_at,s.latency,r.token
            FROM runtime_schedule s JOIN runtime_results r ON r.source_id=s.id
            WHERE s.id IN ({placeholders}) ORDER BY s.id{lock}""",ids).fetchall()}
        if len(held)!=len(ids) or any(held[sid]['token']!=tokens[sid] for sid in ids):
            raise ValueError('ack_lease_mismatch')
        updates=[];events=[];cycles=set()
        for record in rows:
            sid=record['source_id'];token=tokens[sid];old=held[sid]
            health=json.loads(old['health'])
            changed=json.loads(old['source'])['url']!=record['url']
            if changed:health={}
            elif record['status'] not in SKIPPED and record.get('checked_at'):
                source=json.loads(old['source'])
                health=update(health,record,target_seconds=source.get('control_interval',300),headroom_seconds=0 if 'control_interval' in source else 30)
                # An explicit owner interval is a setting, not the adaptive
                # scheduler's freshness ceiling. Never shorten server cooldowns.
                if not health.get('consecutive_errors') and 'control_interval' in source:
                    health['next_check_at']=iso(max(stamp(record['checked_at'])+source['control_interval'],stamp(record.get('retry_after'))))
                if health.get('consecutive_errors'):
                    delay=source.get('control_retry_delay',0)
                    if 'control_retry_limit' in source and health['consecutive_errors']>source['control_retry_limit']:
                        # After the rapid-retry allowance, keep a timed recovery
                        # probe. A failed source cannot require a manual reset.
                        delay=max(delay,3600)
                    health['next_check_at']=iso(max(stamp(health['next_check_at']),stamp(record['checked_at'])+delay))
            completed=0 if changed else stamp(record.get('checked_at')) or old['last_completed_at']
            updates.append((json.dumps(health),stamp(health.get('next_check_at')),completed,
                .7*old['latency']+.3*max(0,record.get('seconds',0)),health.get('consecutive_errors',0),sid))
            values=check_values(record,token,completed)
            if values is not None:
                events.append(values)
                if completed>0:cycles.add(math.ceil(completed/300)*300)
        # psycopg 3 pipelines executemany. The checked rows remain locked until
        # pending deletion commits. A mismatched receipt rolls back the batch.
        cursor=self.db.cursor()
        try:
            changes="""UPDATE runtime_schedule SET health=?,next_check_at=?,last_completed_at=?,
                lease_until=0,lease_token=NULL,latency=?,failures=? WHERE id=?"""
            for sql,values in ((changes,updates),(CHECK_UPSERT,events)):
                if values:cursor.executemany(sql if self.sqlite else sql.replace('?','%s'),values)
        finally:cursor.close()
        pairs=','.join('(?,?)' for _ in ids)
        args=tuple(v for sid in ids for v in (sid,tokens[sid]))
        removed=self.execute(f'DELETE FROM runtime_results WHERE (source_id,token) IN ({pairs})',args)
        if removed.rowcount!=len(ids):raise ValueError('ack_lease_mismatch')
        self.execute(f'DELETE FROM runtime_dead_letters WHERE source_id IN ({placeholders})',ids)
        self.changed_cycles.update(cycles)
        self.changed_cycles.update(end + 300 for end in cycles)

    def social_holds(self,now):
        """Bounded diagnostic. No source identifiers, URLs or free-form errors."""
        from source_health import BLOCKED,LIMITED,PROVIDER_DEFERRED,TRANSIENT_SOCIAL
        kinds=sorted(LIVE_SOCIAL_PLATFORMS)
        marks=','.join('?' for _ in kinds)
        status=("json_extract(health,'$.collector_status')" if self.sqlite else
                "health::jsonb->>'collector_status'")
        rows=self.execute(f"""SELECT {self._platform_sql()} AS platform,{status} AS outcome,
            COUNT(*) AS n,MIN(next_check_at) AS earliest
            FROM runtime_schedule WHERE enabled=1 AND next_check_at>? AND lease_token IS NULL
            AND {self._platform_sql()} IN ({marks})
            AND id NOT IN (SELECT source_id FROM runtime_results)
            GROUP BY 1,2""",(now,*kinds)).fetchall()
        counts={}
        for row in rows:
            reason=row['outcome'] or ''
            if reason.startswith('robots_'):key='robots'
            elif reason in BLOCKED or reason in ('auth_required','private_profile','private_account','forbidden','access_restricted'):key='access'
            elif reason in LIMITED:key='rate'
            elif reason in PROVIDER_DEFERRED:key='provider'
            elif reason in TRANSIENT_SOCIAL:key='retry'
            elif reason in ('ok','no_new_posts','no_public_posts'):key='interval'
            elif reason in ('http_404','http_410'):key='missing'
            else:key='other'
            group=counts.setdefault(row['platform'],{})
            group[key]=group.get(key,0)+row['n']
            delay=max(0,math.ceil(row['earliest']-now))
            group['next_seconds']=min(group.get('next_seconds',delay),delay)
        return counts

    def control_sources(self):
        # Control needs timestamps and settings, never the full per-reader
        # health history or references for every source on every refresh.
        source='source' if self.sqlite else 'source::jsonb'
        health='health' if self.sqlite else 'health::jsonb'
        rows=self.execute(f"""SELECT id,enabled,priority,next_check_at,failures,
            COALESCE({source}->>'name',id) AS name,{source}->>'platform' AS platform,
            {health}->>'last_checked_at' AS last_checked_at,
            {health}->>'last_success_at' AS last_success_at,{health}->>'collector_status' AS status,
            CAST({health}->>'actual_interval_seconds' AS DOUBLE PRECISION) AS actual_interval_seconds,
            COALESCE(CAST({source}->>'control_interval' AS INTEGER),300) AS "interval",
            COALESCE(CAST({source}->>'control_retry_limit' AS INTEGER),20) AS retry_limit,
            COALESCE(CAST({source}->>'control_retry_delay' AS INTEGER),60) AS retry_delay
            FROM runtime_schedule""").fetchall()
        return [{**dict(row),'enabled':bool(row['enabled'])} for row in rows]

    def metrics(self, now):
        # Aggregate on the server, returning one compact row per platform
        # rather than transmitting every source/configuration/health object.
        platform=self._platform_sql('s.source')
        rows=self.execute(f"""WITH queued AS (
            SELECT {platform} AS platform,s.enabled,s.last_attempt_at,
                CASE WHEN s.next_check_at<=? THEN 1 ELSE 0 END AS due_any,
                CASE WHEN s.enabled=1 AND s.next_check_at>0 AND s.next_check_at<=?
                     THEN ?-s.next_check_at ELSE -1 END AS due_lag,
                CASE WHEN s.lease_until>? THEN 1 ELSE 0 END AS leased,
                CASE WHEN r.source_id IS NOT NULL THEN 1 ELSE 0 END AS pending_result
            FROM runtime_schedule s LEFT JOIN runtime_results r ON r.source_id=s.id)
            SELECT platform,COUNT(*) AS registered,SUM(enabled) AS active,
                SUM(enabled*due_any) AS due_any,SUM(CASE WHEN due_lag>=0 THEN 1 ELSE 0 END) AS due,
                SUM(leased) AS leased,SUM(pending_result) AS pending_results,
                SUM(CASE WHEN due_lag>=300 THEN 1 ELSE 0 END) AS overdue_5m,
                SUM(CASE WHEN due_lag>=1800 THEN 1 ELSE 0 END) AS overdue_30m,
                SUM(CASE WHEN due_lag>=3600 THEN 1 ELSE 0 END) AS overdue_60m,
                MAX(due_lag) AS oldest_due_seconds,MAX(last_attempt_at) AS last_attempt_at
            FROM queued GROUP BY platform ORDER BY platform""",(now,now,now,now)).fetchall()
        platforms={}; due_any=0; last_attempts=[]
        for raw in rows:
            row=dict(raw)
            platform=row.pop('platform')
            due_any+=row.pop('due_any')
            last_attempts.append(row.pop('last_attempt_at'))
            row['oldest_due_seconds']=max(0,row['oldest_due_seconds'])
            platforms[platform]=row
        pending=self.execute('''SELECT COUNT(*) AS n,MIN(created_at) AS oldest,
            COALESCE(SUM(bytes),0) AS bytes FROM runtime_results''').fetchone()
        def total(key):return sum(row[key] for row in platforms.values())
        from nextbrowser_signals import health as signal_health
        return {**signal_health(os.getenv('ARGUS_NEXTBROWSER_DIR'), now),
                'registered':total('registered'),'active':total('active'),
                'platform_queues':platforms,
                'dead_letters':self.execute('SELECT COUNT(*) AS n FROM runtime_dead_letters').fetchone()['n'],
                'pending_results':pending['n'],'pending_bytes':pending['bytes'],
                'oldest_pending_seconds':max(0,now-pending['oldest']) if pending['oldest'] else 0,
                'leased':total('leased'),
                'open_circuits':self.execute('SELECT COUNT(*) AS n FROM runtime_circuits WHERE until_at>?',(now,)).fetchone()['n'],
                'oldest_due_seconds':max((row['oldest_due_seconds'] for row in platforms.values()),default=0),
                'due':due_any,'overdue_5m':total('overdue_5m'),'overdue_30m':total('overdue_30m'),
                'overdue_60m':total('overdue_60m'),
                'last_attempt_at':max(last_attempts,default=0)}
