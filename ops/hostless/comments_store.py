"""Durable comment jobs and verified, paginated private Drive read model.

Uses the supervisor's existing PostgreSQL session lock. SQLite is test-only.
Comment and cursor updates are one transaction; publication retries independently.

PostgreSQL is a transit buffer only: after Drive page + catalog read-back succeeds,
full comment bodies and version history are purged locally. The ARGUS UI reads
historical comments exclusively from Google Drive pages referenced by
comments-catalog.json.
"""
import hashlib
from itertools import islice
import json
import os
import random
import signal
import subprocess
import sys
import time
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from drive_store import encoded
from comment_schedule import delay, retry_seconds
from comment_priority import topic_priority, page_priority, staff_statement

STATUSES={'success','partial','rate_limited','auth_required','forbidden','unsupported','failed'}
PLATFORMS=('threads','telegram','youtube','facebook','instagram','tiktok','rss','wordpress','reddit',
           'x','vk','ok','max','mailru','rutube','whatsapp')
# Extra turns use anonymous readers only. A missing public excerpt still
# needs the ordinary maintenance turn, with its existing provider gates.
PUBLIC_SOCIAL=frozenset({'facebook','instagram','tiktok','x','vk','ok','max','mailru'})
PUBLIC_BASE=frozenset({'threads','telegram','youtube','rss','wordpress'})
PUBLIC_POLL_PLATFORMS=PUBLIC_BASE|PUBLIC_SOCIAL|{'reddit'}
# Bound in-flight comment bodies retained in PostgreSQL before Drive archival.
MAX_LIVE_COMMENT_BYTES=32*1024**2
MAX_PUBLISH_COMMENTS=500
MAX_PUBLISH_VERSIONS=500
PAGE_SIZE=100
# Cloud tokens for Oracle/Apify comment escalation. Never pass DB/Drive/registry secrets.
# Anonymous-only still allows these: no social logins/cookies, only public cloud providers.
CLOUD_COMMENT_ENV=frozenset({
    'ARGUS_CLOUD_PROVIDERS','ARGUS_CRAWLEE_CLOUD_BASE_URL','ARGUS_CRAWLEE_CLOUD_TOKEN',
    'ARGUS_SOURCE_ACTOR_TOKEN','ARGUS_APIFY_TOKEN','ARGUS_APIFY_DAILY_RUN_BUDGET',
    'ARGUS_APIFY_MONTHLY_USD_BUDGET','ARGUS_APIFY_RESERVE_USD_PER_RUN',
    'ARGUS_CLOUD_PLATFORMS','ARGUS_CLOUD_ACTOR_BATCH_SIZE',
    'ARGUS_CLOUD_ACTOR_FACEBOOK','ARGUS_CLOUD_ACTOR_INSTAGRAM','ARGUS_CLOUD_ACTOR_THREADS',
    'ARGUS_CLOUD_ACTOR_TIKTOK','ARGUS_CLOUD_ACTOR_X','ARGUS_CLOUD_ACTOR_VK','ARGUS_CLOUD_ACTOR_OK',
    'ARGUS_APIFY_ACTOR_FACEBOOK','ARGUS_APIFY_ACTOR_THREADS','ARGUS_APIFY_ACTOR_TIKTOK',
    'ARGUS_APIFY_ACTOR_X','ARGUS_APIFY_ACTOR_VK','ARGUS_APIFY_ACTOR_OK',
})


def iso(now):return datetime.fromtimestamp(now,timezone.utc).isoformat()


def terminate(proc):
    if os.name=='posix':
        try:os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError:pass
    else:proc.kill()


def timestamp(value):
    try:
        if isinstance(value,(int,float)):return iso(value)
        if not value:return None
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        return parsed.astimezone(timezone.utc).isoformat() if parsed.tzinfo else None
    except (ValueError,AttributeError,OverflowError,OSError):return None


def key(platform,post_id,external):
    return hashlib.sha256(encoded([platform,post_id,str(external)])).hexdigest()


def discussion_priority(post):
    return max(post.get('dsns_post_priority',0),post.get('dsns_reply_priority',0))


def reply_priority(rows,context):
    return max((topic_priority(r['text'],context) for r in rows
                if isinstance(r,dict) and r.get('id') and isinstance(r.get('text'),str)
                and r.get('public') is not False and not r.get('isPrivate')),default=0)


def normalize(post,row,now):
    external=str(row.get('id') or '')
    text=row.get('text')
    if not external or not isinstance(text,str) or not text.strip():return None
    parent=row.get('parent_id')
    provider=row.get('collection_provider') or row.get('provider')
    if provider not in ('native','oracle','apify'):provider=None
    published=timestamp(row.get('published_at')) or timestamp(row.get('timestamp')) or timestamp(row.get('created_at'))
    media=row.get('media') if isinstance(row.get('media'),list) else None
    if media is not None:
        media=[m for m in media if isinstance(m,str) and m.startswith('https://')][:8] or None
    value=dict(id=key(post['platform'],post['id'],external),external_id=external[:300],post_id=post['id'],
        platform=post['platform'],source_id=post.get('source_id',''),source_name=post.get('source_name',''),
        post_url=post.get('url',''),post_text=(post.get('text') or post.get('title') or '')[:600],
        origin=post.get('origin','unknown'),parent_id=key(post['platform'],post['id'],parent) if parent else None,
        author=str(row.get('author') or '')[:200],text=text[:16000],url=str(row.get('url') or '')[:2048],
        published_at=published,updated_at=timestamp(row.get('updated_at')),
        published_at_precision='approximate' if row.get('published_at_precision')=='approximate' else 'source',
        collected_at=iso(now),likes=row.get('likes') if type(row.get('likes')) is int else None,
        reply_count=row.get('reply_count') if type(row.get('reply_count')) is int else None,
        sentiment='unknown',collection_status='partial')
    if post.get('staff_statement') is True:value['staff_statement']=True
    if provider:value['collection_provider']=provider
    if media:value['media']=media
    return value


class Comments:
    def __init__(self,db,*,sqlite=False,clock=time.time):
        self.db,self.sqlite,self.clock=db,sqlite,clock
        self.synced={};self.published=None;self.last_publish=0;self.page_cache={};self.running=None;self.next_scan=0
        self.deferred_page=None
        self.priority_turn={True:True,False:True}
        self.public_turn=0
        self.sql('''CREATE TABLE IF NOT EXISTS comment_jobs (
            id TEXT PRIMARY KEY, post TEXT NOT NULL, cursor TEXT, status TEXT NOT NULL,
            reason TEXT NOT NULL, due DOUBLE PRECISION NOT NULL, checked DOUBLE PRECISION NOT NULL DEFAULT 0,
            failures INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1)''')
        self.sql('CREATE INDEX IF NOT EXISTS comment_due ON comment_jobs(enabled,due,checked)')
        platform_expr="json_extract(post,'$.platform')" if self.sqlite else "(post::jsonb->>'platform')"
        date_expr="json_extract(post,'$.published_at')" if self.sqlite else "(post::jsonb->>'published_at')"
        # Avoid a full archive scan for every platform on each comment turn.
        self.sql(f'''CREATE INDEX IF NOT EXISTS comment_platform_turn
            ON comment_jobs ({platform_expr},enabled,due,checked,{date_expr} DESC)''')
        self.sql('''CREATE TABLE IF NOT EXISTS collected_comments (
            id TEXT PRIMARY KEY, post_id TEXT NOT NULL, platform TEXT NOT NULL, source_id TEXT NOT NULL,
            published_at TEXT, collected_at TEXT NOT NULL, payload TEXT NOT NULL)''')
        self.sql('CREATE INDEX IF NOT EXISTS comment_post ON collected_comments(post_id)')
        self.sql('CREATE INDEX IF NOT EXISTS comment_platform_date ON collected_comments(platform,published_at)')
        self.sql('CREATE INDEX IF NOT EXISTS comment_source ON collected_comments(source_id,collected_at)')
        self.sql('''CREATE TABLE IF NOT EXISTS comment_versions (
            id TEXT NOT NULL, sha TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(id,sha))''')
        self.sql('''CREATE TABLE IF NOT EXISTS comment_circuits (
            platform TEXT PRIMARY KEY, until_at DOUBLE PRECISION NOT NULL)''')
        self.sql('CREATE TABLE IF NOT EXISTS comment_turns (platform TEXT PRIMARY KEY, reserved DOUBLE PRECISION NOT NULL)')
        self.sql('''CREATE TABLE IF NOT EXISTS comment_activity (
            id TEXT PRIMARY KEY, last_new DOUBLE PRECISION NOT NULL DEFAULT 0,
            quiet_scans INTEGER NOT NULL DEFAULT 0, new_count INTEGER NOT NULL DEFAULT 0)''')
        self.sql('CREATE TABLE IF NOT EXISTS comment_lane_turns (platform TEXT PRIMARY KEY, turns INTEGER NOT NULL)')
        # One-time upgrade of jobs previously excluded before any public request.
        for platform,reason in [('telegram','telegram_user_session_required'),*[(p,'comment_adapter_not_available') for p in ('threads','x','vk','ok','max')]]:
            self.sql("UPDATE comment_jobs SET status='pending',reason='',checked=0,due=? WHERE reason=? AND post LIKE ?",
                (self.clock(),reason,'%"platform":"'+platform+'"%'))
        self.sql("DELETE FROM comment_circuits WHERE platform='telegram' AND NOT EXISTS (SELECT 1 FROM comment_jobs WHERE post LIKE ? AND (status='rate_limited' OR (status='auth_required' AND reason!='telegram_user_session_required')))",
            ('%"platform":"telegram"%',))
        # Repair only circuits caused by an absent public excerpt, never a real
        # login gate or rate limit. A single page cannot establish platform access.
        platform_expr="json_extract(j.post,'$.platform')" if self.sqlite else "j.post::jsonb->>'platform'"
        self.sql(f'''DELETE FROM comment_circuits WHERE platform IN ('facebook','instagram','tiktok')
            AND EXISTS (SELECT 1 FROM comment_jobs j WHERE {platform_expr}=comment_circuits.platform
                AND j.reason='public_comments_not_exposed')
            AND NOT EXISTS (SELECT 1 FROM comment_jobs j WHERE {platform_expr}=comment_circuits.platform
                AND (j.status='rate_limited' OR (j.status='auth_required' AND j.reason!='public_comments_not_exposed')))''')

    def sql(self,query,args=()):return self.db.execute(query if self.sqlite else query.replace('?','%s'),args)
    def transaction(self):return self.db if self.sqlite else self.db.transaction()

    def _archived_payload(self,payload):
        try:return bool(json.loads(payload).get('archived'))
        except (TypeError,ValueError):return False

    def _live_filter_sql(self):
        if self.sqlite:
            return "(json_extract(payload,'$.archived') IS NULL OR json_extract(payload,'$.archived')!=1)"
        return "(payload::jsonb->>'archived' IS DISTINCT FROM 'true')"

    def live_comment_bytes(self):
        if self.sqlite:
            row=self.sql(f"SELECT COALESCE(SUM(LENGTH(CAST(payload AS BLOB))),0) AS n FROM collected_comments WHERE {self._live_filter_sql()}").fetchone()
        else:
            row=self.sql(f"SELECT COALESCE(SUM(octet_length(payload)),0) AS n FROM collected_comments WHERE {self._live_filter_sql()}").fetchone()
        return int(row['n'] if isinstance(row,dict) else row[0] or 0)

    def stub_payload(self,value,digest,page_sha=None):
        stub=dict(id=value['id'],post_id=value['post_id'],platform=value['platform'],source_id=value.get('source_id',''),
            published_at=value.get('published_at'),collected_at=value.get('collected_at'),archived=True,
            content_sha=digest,drive_page_sha=page_sha)
        # Keep enough metadata to reproduce the original page hash on retries.
        for field in ('post_comments_count','post_comments_checked_at'):
            if field in value:stub[field]=value[field]
        return encoded(stub).decode()

    def upsert(self,post,rows,now,status='partial',*,with_deferral=False):
        changed=0
        live_bytes=self.live_comment_bytes()
        for raw in rows:
            value=normalize(post,raw,now)
            if not value:continue
            value['collection_status']='collected' if status=='success' else 'partial'
            old=self.sql('SELECT payload FROM collected_comments WHERE id=?',(value['id'],)).fetchone()
            if old:
                previous=json.loads(old['payload'])
                # A count belongs to the original observation. Rechecking a
                # discussion alone must never publish every comment again.
                for field in ('post_comments_count','post_comments_checked_at'):
                    if field in previous:value[field]=previous[field]
                if previous.get('archived'):
                    value['collected_at']=previous.get('collected_at') or value['collected_at']
                    payload=encoded(value).decode()
                    digest=hashlib.sha256(payload.encode()).hexdigest()
                    # Same body already durable on Drive — keep the compact stub.
                    if previous.get('content_sha')==digest:continue
                else:
                    value['collected_at']=previous['collected_at']
                    if all(previous.get(k)==value.get(k) for k in ('text','platform','published_at')) and previous.get('analysis'):
                        value['analysis']=previous['analysis'];value['sentiment']=previous.get('sentiment','unknown')
                    # Preserve first observed collection_provider unless a richer provider lands.
                    if previous.get('collection_provider') and not value.get('collection_provider'):
                        value['collection_provider']=previous['collection_provider']
                    if value==previous:continue
                    payload=encoded(value).decode();digest=hashlib.sha256(payload.encode()).hexdigest()
            else:
                total=raw.get('post_comments_count')
                if value['platform']=='telegram' and type(total) is int and 0 < total <= 9007199254740991:
                    value.update(post_comments_count=total,post_comments_checked_at=iso(now))
                payload=encoded(value).decode();digest=hashlib.sha256(payload.encode()).hexdigest()
            previous_bytes=len(old['payload'].encode('utf-8')) if old and not self._archived_payload(old['payload']) else 0
            growth=len(payload.encode('utf-8'))-previous_bytes
            if live_bytes+growth>MAX_LIVE_COMMENT_BYTES:
                # Backpressure: keep undelivered work out of an overflowing transit buffer.
                return (changed,True) if with_deferral else changed
            self.sql('''INSERT INTO collected_comments VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                published_at=excluded.published_at,payload=excluded.payload''',
                (value['id'],value['post_id'],value['platform'],value['source_id'],value['published_at'],value['collected_at'],payload))
            self.sql('INSERT INTO comment_versions VALUES(?,?,?,?) ON CONFLICT(id,sha) DO NOTHING',(value['id'],digest,iso(now),payload))
            live_bytes+=growth;changed+=1
        return (changed,False) if with_deferral else changed

    def sync(self,posts,sources=None):
        now=self.clock();active=None if sources is None else {s['id'] for s in sources if s.get('enabled',True)}
        fingerprints={};deferred=set()
        iterator=iter(posts)
        # Bound both libpq's result buffer and serialized upsert payloads. Keep
        # the transaction and cache acknowledgement at their original boundary.
        with self.transaction():
            while batch := list(islice(iterator,128)):
                ids=[post['id'] for post in batch if post.get('id')]
                existing={}
                if ids:
                    marks=','.join('?' for _ in ids)
                    for r in self.sql(f'SELECT id,post FROM comment_jobs WHERE id IN ({marks})',ids).fetchall():
                        previous=json.loads(r['post'])
                        existing[r['id']]=(previous.get('url'),previous.get('dsns_reply_priority',0))
                pending=[];embedded=[]
                for post in batch:
                    if post.get('sample') or not post.get('id') or not post.get('url'):continue
                    enabled=int(active is None or post.get('source_id') in active)
                    fields=('id','platform','source_id','source_name','url','text','title','published_at','origin','public_comments','instagram_comments','platform_post_id','conversation_id')
                    value={k:post[k] for k in fields if k in post}
                    # Match the full text before reducing it to the excerpt used
                    # for network jobs. Only small integer hints persist.
                    if post['platform']!='reddit':
                        context=' '.join(str(post.get(k) or '') for k in ('source_name','origin'))
                        body=' '.join(str(post.get(k) or '') for k in ('title','text'))
                        rank=topic_priority(body,context)
                        if staff_statement(body):
                            value['staff_statement']=True
                            rank=max(rank,1)
                        if rank:value['dsns_post_priority']=rank
                        for field in ('public_comments','instagram_comments'):
                            if value.get(field):
                                tier=reply_priority(value[field],body)
                                if tier>value.get('dsns_reply_priority',0):value['dsns_reply_priority']=tier
                    value['text']=str(value.get('text',''))[:600]
                    fingerprint=hashlib.sha256(encoded([value,enabled])).hexdigest()
                    if self.synced.get(post['id'])==fingerprint:continue
                    previous_url,previous_tier=existing.get(post['id'],(None,0))
                    if previous_url==post['url'] and previous_tier>value.get('dsns_reply_priority',0):
                        value['dsns_reply_priority']=previous_tier
                    if previous_url and previous_url!=post['url']:
                        self.sql("UPDATE comment_jobs SET cursor=NULL,due=?,status='pending',failures=0 WHERE id=?",(now,post['id']))
                        self.sql('DELETE FROM comment_activity WHERE id=?',(post['id'],))
                    status,reason='pending',''
                    platform=post['platform']
                    if platform not in PLATFORMS:
                        status,reason='unsupported','comment_adapter_not_available'
                    pending.append((post['id'],encoded(value).decode(),status,reason,now if status=='pending' else now+86400,enabled,0 if status=='pending' else now))
                    for field in ('public_comments','instagram_comments'):
                        if value.get(field):embedded.append((value,value[field]))
                    fingerprints[post['id']]=fingerprint
                query='''INSERT INTO comment_jobs(id,post,status,reason,due,enabled,checked) VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET post=excluded.post,enabled=excluded.enabled'''
                if pending:
                    cursor=self.db.cursor()
                    try:cursor.executemany(query if self.sqlite else query.replace('?','%s'),pending)
                    finally:cursor.close()
                for value,rows in embedded:
                    _,full=self.upsert(value,rows,now,with_deferral=True)
                    if full:
                        deferred.add(value['id']);fingerprints.pop(value['id'],None)
        self.synced.update(fingerprints)
        while len(self.synced)>4096:self.synced.pop(next(iter(self.synced)))
        return deferred

    def due(self,limit=4,*,platforms=PLATFORMS,public_only=False):
        turns={r['platform']:r['reserved'] for r in self.sql('SELECT * FROM comment_turns').fetchall()}
        platforms=sorted((p for p in PLATFORMS if p in platforms),key=lambda p:turns.get(p,0))
        date="json_extract(j.post,'$.published_at')" if self.sqlite else "j.post::jsonb->>'published_at'"
        platform_expr="json_extract(j.post,'$.platform')" if self.sqlite else "j.post::jsonb->>'platform'"
        lanes={r['platform']:r['turns'] for r in self.sql('SELECT * FROM comment_lane_turns').fetchall()}
        def rank(field):
            value=f"json_extract(j.post,'$.{field}')" if self.sqlite else f"j.post::jsonb->>'{field}'"
            return f'COALESCE(CAST({value} AS INTEGER),0)'
        highest='MAX' if self.sqlite else 'GREATEST'
        score=f"{highest}({rank('dsns_post_priority')},{rank('dsns_reply_priority')})"
        found=[]
        for platform in platforms:
            # Reserve turns for new posts, unfinished pages, active discussions,
            # and oldest overdue work. An endless backfill cannot starve live work.
            lane=lanes.get(platform,0)%4
            preference=("j.checked=0", "j.cursor IS NOT NULL", "a.last_new>"+str(self.clock()-3600), "1=1")[lane]
            order=(date+' DESC NULLS LAST,j.due,j.id') if lane==0 else 'j.due,j.checked,j.id'
            # Keep the oldest turn unconditional and a dedicated fresh turn
            # every second rotation even under continuous high-priority load.
            if platform!='reddit' and (lane in (1,2) or lanes.get(platform,0)%8==0):
                order=score+' DESC,'+order
            extra=''
            if public_only and (platform=='threads' or platform in PUBLIC_SOCIAL):
                extra="""AND j.cursor IS NULL AND j.reason NOT IN
                    ('threads_replies_not_exposed','threads_post_not_verified','public_comments_not_exposed',
                     'mailru_public_comments_not_exposed','discussion_post_mismatch')"""
            rows=self.sql(f'''SELECT j.* FROM comment_jobs j LEFT JOIN comment_activity a ON a.id=j.id
                LEFT JOIN comment_circuits c ON c.platform={platform_expr}
                WHERE j.enabled=1 AND j.due<=? AND {platform_expr}=? AND (c.until_at IS NULL OR c.until_at<=?) {extra}
                ORDER BY CASE WHEN {preference} THEN 0 ELSE 1 END,{order} LIMIT ?''',
                (self.clock(),platform,self.clock(),limit)).fetchall()
            if rows:found.append(rows)
        # Alternate with strict platform rotation. The anonymous and regular
        # workers share one child but reserve fair turns independently.
        if self.priority_turn[public_only]:
            def priority(rows):
                post=json.loads(rows[0]['post'])
                tier=discussion_priority(post)
                return tier, bool(tier and post['platform']=='threads')
            found.sort(key=priority,reverse=True)
        # One turn per platform before additional jobs from the same platform.
        return ([rows[0] for rows in found]+[row for rows in found for row in rows[1:]])[:limit]

    def acknowledge(self,job,answer,*,with_deferral=False):
        now=self.clock();post=json.loads(job['post']);status=answer.get('status','failed')
        if status not in STATUSES:raise ValueError('invalid_comment_status')
        published=timestamp(post.get('published_at'))
        age=now-datetime.fromisoformat(published).timestamp() if published else 86400*8
        cursor=answer.get('cursor')
        if cursor and job['cursor'] and cursor==json.loads(job['cursor']) and status in ('success','partial'):
            answer={**answer,'status':'failed','reason':'pagination_stalled'};status='failed'
        failures=job['failures']+1 if status in ('failed','rate_limited') else 0
        with self.transaction():
            current=self.sql('SELECT * FROM comment_jobs WHERE id=?',(job['id'],)).fetchone()
            # Ignore delayed results for a changed URL, cursor, or disabled source.
            if not current or not current['enabled'] or any(current[k]!=job[k] for k in ('post','cursor','checked','status')):
                return (0,False) if with_deferral else 0
            before=self.sql('SELECT COUNT(*) AS n FROM collected_comments WHERE post_id=?',(post['id'],)).fetchone()['n']
            changed,deferred=self.upsert(post,answer.get('rows',[]),now,status,with_deferral=True)
            after=self.sql('SELECT COUNT(*) AS n FROM collected_comments WHERE post_id=?',(post['id'],)).fetchone()['n']
            previous=self.sql('SELECT * FROM comment_activity WHERE id=?',(post['id'],)).fetchone()
            activity=dict(previous) if previous else dict(last_new=0,quiet_scans=0,new_count=0)
            activity['new_count']=after-before
            if after>before:activity.update(last_new=now,quiet_scans=0)
            elif not deferred and status in ('success','partial') and not cursor:activity['quiet_scans']+=1
            self.sql('''INSERT INTO comment_activity VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                last_new=excluded.last_new,quiet_scans=excluded.quiet_scans,new_count=excluded.new_count''',
                (post['id'],activity['last_new'],activity['quiet_scans'],activity['new_count']))
            if deferred:
                # Keep the exact input cursor and identity until all returned
                # bodies fit. Drive publication can reclaim capacity meanwhile.
                self.sql('UPDATE comment_jobs SET reason=?,due=? WHERE id=?',
                    ('comment_body_capacity_deferred',now+60,post['id']))
                return (changed,True) if with_deferral else changed
            wait=delay(age,activity,now,status,failures,cursor,answer.get('retry_after'))
            if post['platform']!='reddit':
                # Remember verified replies even after Drive replaces their
                # bodies with stubs. The next ordinary sync preserves this hint.
                reply=reply_priority(answer.get('rows',[]),post.get('text',''))
                if reply>post.get('dsns_reply_priority',0):
                    post['dsns_reply_priority']=reply
                    self.sql('UPDATE comment_jobs SET post=? WHERE id=?',(encoded(post).decode(),job['id']))
                if (discussion_priority(post) and status in ('success','partial') and age<86400
                        and not cursor and not retry_seconds(answer.get('retry_after'))):
                    wait=min(wait,300)
            if failures:wait+=random.uniform(0,30)
            # Access errors preserve continuation; successful full scans reset it.
            next_cursor=json.dumps(cursor) if cursor else None
            if status not in ('success','partial'):next_cursor=job['cursor']
            self.sql('UPDATE comment_jobs SET cursor=?,status=?,reason=?,due=?,checked=?,failures=? WHERE id=?',
                (next_cursor,status,str(answer.get('reason',''))[:160],now+wait,now,failures,job['id']))
            if status=='rate_limited' or retry_seconds(answer.get('retry_after')) or (status=='auth_required' and answer.get('reason')!='public_comments_not_exposed'):
                self.sql('''INSERT INTO comment_circuits VALUES(?,?) ON CONFLICT(platform) DO UPDATE SET
                    until_at=CASE WHEN comment_circuits.until_at>excluded.until_at THEN comment_circuits.until_at ELSE excluded.until_at END''',
                    (post['platform'],now+wait))
            self.sql('INSERT INTO comment_lane_turns VALUES(?,1) ON CONFLICT(platform) DO UPDATE SET turns=comment_lane_turns.turns+1',(post['platform'],))
        return (changed,False) if with_deferral else changed

    def public_jobs(self):
        # Reserve one of three native opportunities for Threads, including
        # posts without any known mention. An ineligible slot falls back to
        # normal public work. Advance on misses so an empty lane cannot stall.
        turn=self.public_turn
        self.public_turn=(turn+1)%3
        if turn!=1:
            pool={'threads'} if turn==0 else PUBLIC_SOCIAL
            jobs=self.due(1,platforms=pool,public_only=True)
            if jobs:return jobs
        pool=PUBLIC_BASE
        if os.getenv('ARGUS_PUBLIC_COMMENT_POLLING')=='1':pool=pool|{'reddit'}
        return self.due(1,platforms=pool,public_only=True)

    def tick(self,emit,*,public_only=False):
        # A child overlaps the news cycle. Never wait for comment networking here.
        if self.deferred_page is not None:
            job,answer,used=self.deferred_page
            # The anonymous supervisor has no Drive writer. Let maintenance
            # drain the buffer before replaying the already-fetched response.
            if public_only or self.clock()<self.next_scan or self.live_comment_bytes()>=used:return
            self.deferred_page=None
            self._accept_page(job,answer,emit)
            if self.deferred_page is not None:return
        if self.running:
            proc,job,started,output=self.running
            if proc.poll() is None and time.monotonic()-started<45:return
            if proc.poll() is None:
                terminate(proc);proc.communicate();answer=dict(status='failed',reason='adapter_timeout')
            else:
                proc.communicate();output.seek(0);out=output.read(4*1024**2+1)
                try:answer=json.loads(out) if proc.returncode==0 and len(out)<4*1024**2 else dict(status='failed',reason='adapter_process_failed')
                except ValueError:answer=dict(status='failed',reason='invalid_adapter_output')
            if not isinstance(answer,dict) or answer.get('status') not in STATUSES or not isinstance(answer.get('rows',[]),list):
                answer=dict(status='failed',reason='invalid_adapter_output')
            output.close();self.running=None
            self._accept_page(job,answer,emit)
            if self.deferred_page is not None:return
        if self.clock()<self.next_scan:return
        if not public_only:self.next_scan=self.clock()+15
        jobs=self.public_jobs() if public_only else self.due(1)
        for job in jobs:
            post=json.loads(job['post'])
            if public_only and post['platform'] not in PUBLIC_POLL_PLATFORMS:
                continue
            circuit=self.sql('SELECT until_at FROM comment_circuits WHERE platform=?',(post['platform'],)).fetchone()
            if circuit and circuit['until_at']>self.clock():
                self.sql('UPDATE comment_jobs SET due=? WHERE id=?',(circuit['until_at'],job['id']))
                continue
            if post['platform'] not in PLATFORMS:
                answer=dict(rows=[],status='unsupported',reason='comment_adapter_not_available')
                self.acknowledge(job,answer)
            else:
                # Anonymous-only blocks social logins/sessions, not public Oracle/Apify tokens.
                allowed={'PATH','HOME','LANG','SSL_CERT_FILE'}
                if not public_only:allowed.update(CLOUD_COMMENT_ENV)
                if not public_only and os.getenv('ARGUS_ANONYMOUS_ONLY')!='1':
                    allowed.update({'ARGUS_YOUTUBE_API_KEY','YOUTUBE_API_KEY',
                        'ARGUS_TELEGRAM_API_ID','ARGUS_TELEGRAM_API_HASH','ARGUS_TELEGRAM_SESSION'})
                    from comment_official import ENVIRONMENT
                    allowed.update(ENVIRONMENT)
                env={k:v for k,v in os.environ.items() if k in allowed}
                if public_only:
                    env['ARGUS_ANONYMOUS_ONLY']='1'
                    self.next_scan=self.clock()+15  # shared launch throttle; empty fast polls do not delay normal polls
                try:
                    output=tempfile.TemporaryFile()
                    proc=subprocess.Popen([sys.executable,str(Path(__file__).resolve().parents[1]/'collect/comment_adapters.py')],
                        stdin=subprocess.PIPE,stdout=output,stderr=subprocess.DEVNULL,env=env,start_new_session=True)
                    proc.stdin.write(encoded({'post':post,'cursor':json.loads(job['cursor']) if job['cursor'] else None}))
                    proc.stdin.close();proc.stdin=None
                    self.running=(proc,job,time.monotonic(),output)
                    self.priority_turn[public_only]=not self.priority_turn[public_only]
                    self.sql('INSERT INTO comment_turns VALUES(?,?) ON CONFLICT(platform) DO UPDATE SET reserved=excluded.reserved',(post['platform'],self.clock()))
                    details={'poll_mode':'public_supervisor'} if public_only else {}
                    emit('comments_started',platform=post['platform'],**details)
                except (ValueError,OSError):
                    if 'output' in locals():output.close()
                    self.acknowledge(job,dict(status='failed',reason='adapter_process_failed'))
                break

    def _accept_page(self,job,answer,emit):
        changed,deferred=self.acknowledge(job,answer,with_deferral=True)
        platform=json.loads(job['post'])['platform']
        if deferred:
            self.deferred_page=(job,answer,self.live_comment_bytes())
            self.next_scan=self.clock()+15
            emit('comments_capacity_deferred',changed=changed,platform=platform)
            return
        emit('comments_checked',checked=1,changed=changed,status=answer.get('status'),
             reason=answer.get('reason'),platform=platform)

    def close(self):
        self.deferred_page=None
        if self.running:
            proc,_,_,output=self.running
            if proc.poll() is None:terminate(proc)
            proc.communicate();output.close();self.running=None

    def metrics(self):
        counts={r['status']:r['n'] for r in self.sql('SELECT status,COUNT(*) AS n FROM comment_jobs GROUP BY status').fetchall()}
        total=self.sql('SELECT COUNT(*) AS n FROM collected_comments').fetchone()['n']
        recent={str(seconds):self.sql('SELECT COUNT(*) AS n FROM collected_comments WHERE collected_at>=?',(iso(self.clock()-seconds),)).fetchone()['n'] for seconds in (300,3600,86400)}
        platform_expr="json_extract(post,'$.platform')" if self.sqlite else "post::jsonb->>'platform'"
        health={}
        for row in self.sql(f'''SELECT {platform_expr} AS platform,status,COUNT(*) AS n,
                MIN(due) AS earliest,MAX(checked) AS checked FROM comment_jobs WHERE enabled=1
                GROUP BY {platform_expr},status''').fetchall():
            item=health.setdefault(row['platform'],dict(statuses={},last_checked=0,oldest_due=None))
            item['statuses'][row['status']]=row['n']
            item['last_checked']=max(item['last_checked'],row['checked'])
            item['oldest_due']=min(item['oldest_due'] or row['earliest'],row['earliest'])
        for row in self.sql('SELECT * FROM comment_circuits WHERE until_at>?',(self.clock(),)).fetchall():
            health.setdefault(row['platform'],{})['paused_until']=row['until_at']
        overdue=self.sql('SELECT COUNT(*) AS n,MIN(due) AS oldest FROM comment_jobs WHERE enabled=1 AND due<=?',(self.clock(),)).fetchone()
        return dict(comments=total,jobs=sum(counts.values()),statuses=counts,recent=recent,
            platforms=health,overdue=overdue['n'],oldest_overdue_seconds=max(0,self.clock()-(overdue['oldest'] or self.clock())))

    def _iter_live_comments(self,limit=MAX_PUBLISH_COMMENTS):
        live=self._live_filter_sql();last='';emitted=0
        while emitted<limit:
            batch=min(PAGE_SIZE,limit-emitted)
            rows=self.sql(f'''SELECT id,payload FROM collected_comments
                WHERE {live} AND id>? ORDER BY id LIMIT ?''',(last,batch)).fetchall()
            if not rows:break
            yield from rows
            emitted+=len(rows);last=rows[-1]['id']

    def _iter_live_versions(self,limit=MAX_PUBLISH_VERSIONS):
        last_id='';last_sha='';emitted=0
        while emitted<limit:
            batch=min(PAGE_SIZE,limit-emitted)
            rows=self.sql('''SELECT id,sha,observed_at,payload FROM comment_versions
                WHERE (id>? OR (id=? AND sha>?)) ORDER BY id,sha LIMIT ?''',
                (last_id,last_id,last_sha,batch)).fetchall()
            if not rows:break
            yield from rows
            emitted+=len(rows);last_id=rows[-1]['id'];last_sha=rows[-1]['sha']

    def _merge_pages(self,existing,added):
        by_sha={page['sha256']:page for page in existing if isinstance(page,dict) and page.get('sha256')}
        for page in added:by_sha[page['sha256']]=page
        return sorted(by_sha.values(),key=lambda page:page.get('last') or page.get('first') or '')

    def _platform_status(self):
        platforms=[]
        platform_expr="json_extract(post,'$.platform')" if self.sqlite else "post::jsonb->>'platform'"
        query=f'''SELECT post,status,reason,checked,due FROM (
            SELECT post,status,reason,checked,due,
              ROW_NUMBER() OVER (PARTITION BY {platform_expr} ORDER BY checked DESC,id) AS rank
            FROM comment_jobs WHERE checked>0) ranked WHERE rank=1'''
        for row in self.sql(query).fetchall():
            p=json.loads(row['post'])['platform']
            if p not in {r['platform'] for r in platforms}:
                platforms.append(dict(platform=p,status=row['status'],reason=row['reason'],
                    checked_at=iso(row['checked']),next_check_at=iso(row['due'])))
        return platforms

    def _is_publishable_comment(self,row):
        """Full bodies only. Compact stubs must never enter Drive comment pages."""
        if not isinstance(row,dict) or row.get('archived'):
            return False
        text=row.get('text')
        return isinstance(text,str) and bool(text.strip()) and row.get('id') and row.get('post_id')

    def _is_publishable_version(self,item):
        payload=item.get('payload')
        if not isinstance(payload,dict) or payload.get('archived'):
            return False
        return self._is_publishable_comment(payload)

    def _purge_delivered(self,comment_refs,version_keys):
        """Replace verified comment bodies with compact stubs; drop archived versions."""
        for comment_id,digest,page_sha,meta in comment_refs:
            stub=self.stub_payload(meta,digest,page_sha)
            self.sql('UPDATE collected_comments SET payload=? WHERE id=?',(stub,comment_id))
        for comment_id,sha in version_keys:
            self.sql('DELETE FROM comment_versions WHERE id=? AND sha=?',(comment_id,sha))

    def publish(self,store):
        # Drive is the durable archive. PostgreSQL only holds undelivered bodies.
        # Existing immutable comments-*.json pages are never rewritten; the catalog
        # only appends newly verified page digests so stubs cannot replace history.
        now=self.clock()
        if now-self.last_publish<60:return False
        existing=store.read_json('comments-catalog.json') or {}
        if existing.get('format')!='argus-comments-catalog-v1':
            existing=dict(format='argus-comments-catalog-v1',pages=[],version_pages=[],metrics={},platforms=[],sources={})
        prior_pages=list(existing.get('pages') or [])
        prior_page_shas={page.get('sha256') for page in prior_pages if isinstance(page,dict)}
        live_rows=list(self._iter_live_comments())
        live_versions=list(self._iter_live_versions())
        if not live_rows and not live_versions:
            self.last_publish=now
            return False
        sources=dict(existing.get('sources') or {})
        new_pages=[];comment_refs=[]
        for offset in range(0,len(live_rows),PAGE_SIZE):
            records=live_rows[offset:offset+PAGE_SIZE]
            rows=[];metas=[]
            for record in records:
                row=json.loads(record['payload'])
                if not self._is_publishable_comment(row):
                    continue
                rows.append(row);metas.append(row)
            if not rows:continue
            raw=encoded({'format':'argus-comments-page-v1','items':rows})
            sources.update({r['source_id']:r.get('source_name') or r['source_id'] for r in rows if r.get('source_id')})
            digest=hashlib.sha256(raw).hexdigest();name='comments-'+digest+'.json'
            file=self.page_cache.get(digest)
            if file is None:
                # Immutable page bytes: identical retry is fine; stub content cannot
                # reuse an historical digest because archived rows are filtered out.
                file=store.put(name,raw)
                if store.read_bytes(name,len(raw))!=raw:raise ValueError('comments_page_readback')
                self.page_cache[digest]=file
            dates=[r['published_at'] or r['collected_at'] for r in rows]
            new_pages.append(dict(id=file,sha256=digest,size=len(raw),count=len(rows),
                dsns_priority=page_priority(rows),
                platforms=sorted({r['platform'] for r in rows}),sources=sorted({r['source_id'] for r in rows}),
                posts=sorted({r['post_id'] for r in rows}),first=min(dates),last=max(dates)))
            for row in metas:
                body=encoded(row).decode()
                comment_refs.append((row['id'],hashlib.sha256(body.encode()).hexdigest(),digest,row))
        version_pages=[];version_keys=[]
        for offset in range(0,len(live_versions),PAGE_SIZE):
            records=live_versions[offset:offset+PAGE_SIZE]
            items=[]
            for r in records:
                item=dict(id=r['id'],sha=r['sha'],observed_at=r['observed_at'],payload=json.loads(r['payload']))
                if not self._is_publishable_version(item):
                    continue
                items.append(item)
            if not items:continue
            raw=encoded({'format':'argus-comment-versions-page-v1','items':items})
            digest=hashlib.sha256(raw).hexdigest();name='comment-versions-'+digest+'.json'
            file=store.put(name,raw)
            if store.read_bytes(name,len(raw))!=raw:raise ValueError('comment_versions_page_readback')
            version_pages.append(dict(id=file,sha256=digest,size=len(raw),count=len(items),
                first=min(i['observed_at'] for i in items),last=max(i['observed_at'] for i in items)))
            version_keys.extend((item['id'],item['sha']) for item in items)
        if not new_pages and not version_pages:
            self.last_publish=now
            return False
        pages=self._merge_pages(prior_pages,new_pages)
        merged_versions=self._merge_pages(existing.get('version_pages') or [],version_pages)
        # Never drop previously verified historical pages from the catalog.
        if not prior_page_shas.issubset({page.get('sha256') for page in pages}):
            raise ValueError('comments_catalog_history_lost')
        live_hashes={page['sha256'] for page in pages}|{page['sha256'] for page in merged_versions}
        self.page_cache={sha:file for sha,file in self.page_cache.items() if sha in live_hashes}
        value=dict(format='argus-comments-catalog-v1',pages=pages,version_pages=merged_versions,
            metrics=self.metrics(),platforms=self._platform_status(),sources=sources,
            transit=dict(live_comment_bytes=self.live_comment_bytes(),pg_authority='undelivered_only'))
        revision=hashlib.sha256(encoded(value)).hexdigest()
        if revision==self.published:self.last_publish=now;return False
        value.update(updated_at=iso(now),revision=revision)
        store.json('comments-catalog.json',value,mutable=True)
        if store.read_json('comments-catalog.json')!=value:raise ValueError('comments_catalog_readback')
        # Purge only after catalog + page bytes were verified above.
        with self.transaction():
            self._purge_delivered(comment_refs,version_keys)
        self.published=revision;self.last_publish=now
        return True
