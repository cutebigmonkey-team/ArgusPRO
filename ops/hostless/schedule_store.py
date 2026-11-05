"""Durable source leases and bounded completed-result spool.

All SQL values are bound. Production uses the existing locked PostgreSQL
session; SQLite is only a deterministic, disposable test implementation.
Archive acknowledgements, never collection completion, advance checkpoints.
"""
import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from source_health import update, SKIPPED

MAX_RESULT = 8 * 1024**2
MAX_SPOOL = 48 * 1024**2


def stamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp() if value else 0.0


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


class ScheduleStore:
    def __init__(self, connection, *, sqlite=False):
        self.db, self.sqlite = connection, sqlite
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
        self.execute('CREATE INDEX IF NOT EXISTS runtime_due ON runtime_schedule(enabled,next_check_at,lease_until)')
        self.execute('''CREATE TABLE IF NOT EXISTS runtime_dead_letters (
            source_id TEXT PRIMARY KEY, category TEXT NOT NULL, failures INTEGER NOT NULL,
            last_failed_at DOUBLE PRECISION NOT NULL)''')

    def execute(self, sql, args=()):
        return self.db.execute(sql if self.sqlite else sql.replace('?', '%s'), args)

    def transaction(self):
        return self.db if self.sqlite else self.db.transaction()

    def sync(self, catalog, state, enabled):
        health = state.get('incremental_polling', {})
        with self.transaction():
            self.execute('UPDATE runtime_schedule SET enabled=0')
            for source in catalog['sources']:
                old = self.execute('SELECT * FROM runtime_schedule WHERE id=?', (source['id'],)).fetchone()
                current = health.get(source['id'], {})
                if current.get('url') != source['url']: current = {}
                active = int(source.get('enabled', True) and source['platform'] in enabled)
                if old is None:
                    self.execute('INSERT INTO runtime_schedule(id,source,health,next_check_at,enabled,last_completed_at) VALUES(?,?,?,?,?,?)',
                                 (source['id'],json.dumps(source),json.dumps(current),stamp(current.get('next_check_at')),active,stamp(current.get('last_checked_at'))))
                else:
                    # A changed URL must never inherit the previous URL's cursor/health.
                    changed = json.loads(old['source'])['url'] != source['url']
                    self.execute('UPDATE runtime_schedule SET source=?,enabled=?,priority=? WHERE id=?',
                                 (json.dumps(source),active,max(-10,min(10,int(source.get('priority',0)))),source['id']))
                    pending = self.execute('SELECT source_id FROM runtime_results WHERE source_id=?',(source['id'],)).fetchone()
                    if not pending and not old['lease_token'] and (changed or stamp(current.get('last_checked_at'))>old['last_completed_at']):
                        self.execute('UPDATE runtime_schedule SET health=?,next_check_at=?,last_completed_at=?,last_attempt_at=? WHERE id=?',
                                     (json.dumps(current),stamp(current.get('next_check_at')),stamp(current.get('last_checked_at')),stamp(current.get('last_checked_at')),source['id']))

    def release_abandoned(self):
        # Called only after acquiring the archive-wide session lock: the prior
        # supervisor cannot still be a writer. Durable results remain reserved.
        self.execute('''UPDATE runtime_schedule SET lease_token=NULL,lease_until=0
            WHERE id NOT IN (SELECT source_id FROM runtime_results)''')

    def claim(self, now, *, limit=32, lease_seconds=600):
        if self.spool_bytes() >= MAX_SPOOL - MAX_RESULT: return []
        rows = self.execute('''SELECT * FROM runtime_schedule WHERE enabled=1 AND next_check_at<=?
            AND lease_until<=? AND id NOT IN (SELECT source_id FROM runtime_results)
            ORDER BY last_reserved_at, next_check_at, priority DESC, id''',(now,now)).fetchall()
        # Oldest sources win, with one reserved turn per waiting platform. The
        # remaining capacity is source-based, not equal shares for 3 vs 628 rows.
        first, rest, seen = [], [], set()
        for row in rows:
            platform=json.loads(row['source'])['platform']
            (rest if platform in seen else first).append(row)
            seen.add(platform)
        chosen=[]; estimated=0.0; browser_count=0; platform_seconds={}
        for row in first+rest:
            source=json.loads(row['source'])
            browser=source['platform'] in {'facebook','threads','vk','ok','whatsapp'}
            if browser and browser_count>=3: continue
            cost=max(1,min(60,row['latency']))
            # Platform locks serialize these jobs even with spare global slots.
            # Reserve their pacing cost before filling a batch; otherwise a
            # large Instagram catalogue spends most leases on deferred jobs.
            platform=source['platform']
            pacing={'instagram':8,'telegram':1,'youtube':1,'tiktok':3,'threads':3,
                    'facebook':1,'vk':2,'ok':2,'x':3}.get(platform,0)
            group=platform if pacing else urlsplit(source['url']).hostname
            if platform_seconds.get(group,0)+cost+pacing>80 and group in platform_seconds:continue
            if len(chosen)>=limit or (len(chosen)>=8 and estimated+cost>240): continue
            token=uuid.uuid4().hex
            # Compare-and-set is the reservation. Another claimant can select
            # the same candidate but cannot obtain the same live lease.
            with self.transaction():
                result=self.execute('''UPDATE runtime_schedule SET lease_token=?,lease_until=?,last_reserved_at=?
                    WHERE id=? AND enabled=1 AND lease_until<=? AND next_check_at<=?
                    AND id NOT IN (SELECT source_id FROM runtime_results)''',
                    (token,now+lease_seconds,now,row['id'],now,now))
            if result.rowcount:
                chosen.append({**source,'_lease_token':token})
                estimated+=cost;browser_count+=int(browser)
                platform_seconds[group]=platform_seconds.get(group,0)+cost+pacing
        return chosen

    def stage(self, payload, now):
        row=payload['record']; sid=row['source_id']; token=payload['token']
        raw=json.dumps(payload,ensure_ascii=False,separators=(',',':'))
        size=len(raw.encode())
        if size>MAX_RESULT: raise ValueError('source_result_too_large')
        with self.transaction():
            existing=self.execute('SELECT token FROM runtime_results WHERE source_id=?',(sid,)).fetchone()
            if existing:
                if existing['token']==token:return
                raise ValueError('source_result_conflict')
            source=self.execute('SELECT * FROM runtime_schedule WHERE id=?',(sid,)).fetchone()
            if not source or source['lease_token']!=token:raise ValueError('expired_source_lease')
            if json.loads(source['source'])['url']!=row['url']:raise ValueError('source_url_changed')
            if self.spool_bytes()+size>MAX_SPOOL:raise ValueError('result_spool_full')
            self.execute('INSERT INTO runtime_results VALUES(?,?,?,?,?)',(sid,token,raw,size,now))
            if row.get('started_at'):
                self.execute('UPDATE runtime_schedule SET last_attempt_at=? WHERE id=?',(stamp(row['started_at']),sid))

    def pending(self,max_bytes=16*1024**2):
        result=[];size=0
        for row in self.execute('SELECT source_id,bytes FROM runtime_results ORDER BY created_at,source_id').fetchall():
            if result and size+row['bytes']>max_bytes:break
            raw=self.execute('SELECT payload FROM runtime_results WHERE source_id=?',(row['source_id'],)).fetchone()
            if raw:result.append(json.loads(raw['payload']));size+=row['bytes']
        return result

    def quarantine(self,source,category,now):
        # A bounded failure ledger (one row/source), never a successful cursor.
        # Retrying from the last archive checkpoint is safe after partial loss.
        with self.transaction():
            self.execute('''INSERT INTO runtime_dead_letters VALUES(?,?,1,?) ON CONFLICT(source_id)
                DO UPDATE SET category=excluded.category, failures=runtime_dead_letters.failures+1,
                last_failed_at=excluded.last_failed_at''',(source['id'],category,now))
            self.execute('''UPDATE runtime_schedule SET lease_token=NULL,lease_until=0,next_check_at=?,failures=failures+1
                WHERE id=? AND lease_token=?''',(now+3600,source['id'],source['_lease_token']))

    def spool_bytes(self):
        return self.execute('SELECT COALESCE(SUM(bytes),0) AS n FROM runtime_results').fetchone()['n']

    def acknowledge(self, report):
        # Invoked in the same transaction as removing runtime_pending, only
        # after the existing Drive writer has verified posts AND cursors.
        for record in report['sources']:
            sid=record['source_id']; token=report.get('lease_tokens',{}).get(sid)
            if not token:continue  # backwards-compatible recovery of old batches
            old=self.execute('SELECT * FROM runtime_schedule WHERE id=?',(sid,)).fetchone()
            result=self.execute('SELECT token FROM runtime_results WHERE source_id=?',(sid,)).fetchone()
            if not old or not result or result['token']!=token:raise ValueError('ack_lease_mismatch')
            health=json.loads(old['health'])
            changed=json.loads(old['source'])['url']!=record['url']
            if changed:health={}
            elif record['status'] not in SKIPPED and record.get('checked_at'):
                health=update(health,record,target_seconds=300,headroom_seconds=30)
            completed=0 if changed else stamp(record.get('checked_at')) or old['last_completed_at']
            self.execute('''UPDATE runtime_schedule SET health=?,next_check_at=?,last_completed_at=?,
                lease_until=0,lease_token=NULL,latency=?,failures=? WHERE id=?''',
                (json.dumps(health),stamp(health.get('next_check_at')),completed,
                 .7*old['latency']+.3*max(0,record.get('seconds',0)),health.get('consecutive_errors',0),sid))
            self.execute('DELETE FROM runtime_results WHERE source_id=? AND token=?',(sid,token))
            self.execute('DELETE FROM runtime_dead_letters WHERE source_id=?',(sid,))

    def metrics(self, now):
        rows=self.execute('SELECT * FROM runtime_schedule').fetchall()
        pending=self.execute('SELECT COUNT(*) AS n,MIN(created_at) AS oldest FROM runtime_results').fetchone()
        return {'registered':len(rows),'active':sum(r['enabled'] for r in rows),
                'dead_letters':self.execute('SELECT COUNT(*) AS n FROM runtime_dead_letters').fetchone()['n'],
                'pending_results':pending['n'],'pending_bytes':self.spool_bytes(),
                'oldest_pending_seconds':max(0,now-pending['oldest']) if pending['oldest'] else 0,
                'leased':sum(r['lease_until']>now for r in rows),
                'due':sum(r['enabled'] and r['next_check_at']<=now for r in rows),
                'last_attempt_at':max((r['last_attempt_at'] for r in rows),default=0)}
