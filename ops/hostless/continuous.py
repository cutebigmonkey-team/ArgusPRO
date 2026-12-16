"""Bounded, overlapping source subprocesses and one archive delivery lane.

The coordinator is the sole SQL owner. The delivery executor never shares SQL
transactions. One delivery/maintenance task and at most five collector processes
can exist; there is no unbounded executor submission queue.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import random
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from schedule_store import MAX_RESULT,MAX_SPOOL,ResultSpoolChanged
from retry_after import retry_after
from provider_outcomes import ProviderOutcomes
from startup import archive_index_code


def _index_storage(pending):
    """Only numeric allocation counters may leave the disposable index."""
    try:
        stats=pending.feed.index.storage_stats()
        keys=('main_bytes','main_limit_bytes','main_free_bytes',
              'temp_bytes','temp_limit_bytes','temp_free_bytes','scratch_available_bytes')
        return {key:stats[key] for key in keys if type(stats.get(key)) is int}
    except Exception:
        # The index may itself be unavailable after SQLITE_FULL or IOERR.
        return {}


class DeferredPackage(ValueError):
    """An invalid durable package that must be held, never acknowledged."""


def cloud_platforms():
    supported={'facebook','threads','tiktok','vk','x','ok','instagram'}
    configured=os.getenv('ARGUS_CLOUD_PLATFORMS')
    return supported if configured is None else supported & {p.strip().lower() for p in configured.split(',')}


@dataclass(frozen=True)
class Limits:
    fast_sources:int=1
    telegram_sources:int=2
    other_sources:int=1
    browser_sources:int=1
    delivery_bytes:int=4*1024**2
    maintenance_seconds:int=60
    shutdown_seconds:int=30

    @classmethod
    def environment(cls):
        values={}
        # Selective cloud batching may raise lane caps; native-only stays tight.
        platforms=cloud_platforms()
        cloud=os.getenv('ARGUS_CLOUD_PROVIDERS')=='1' and bool(platforms)
        other_high=4 if cloud and platforms & {'x','tiktok','threads','instagram'} else 2
        browser_high=4 if cloud and platforms & {'facebook','threads','vk','ok','whatsapp'} else 2
        if cloud:
            values['delivery_bytes']=4*1024**2
        for field,(low,high) in {'fast_sources':(1,2),'telegram_sources':(1,2),
                'other_sources':(1,other_high),'browser_sources':(1,browser_high),
                'delivery_bytes':(64*1024,8*1024**2),'maintenance_seconds':(30,3600),
                'shutdown_seconds':(5,120)}.items():
            raw=os.getenv('ARGUS_CONTINUOUS_'+field.upper())
            if raw is not None:
                value=int(raw)
                if not low<=value<=high:raise ValueError('invalid_continuous_limit_'+field)
                values[field]=value
        return cls(**values)

    def cloud_claim_limit(self, lane_limit):
        """When cloud providers are on, claim up to Actor batch size so one Child
        can coalesce many same-platform sources into one paid run."""
        if os.getenv('ARGUS_CLOUD_PROVIDERS')!='1':
            return lane_limit
        raw=os.getenv('ARGUS_CLOUD_ACTOR_BATCH_SIZE')
        try:
            batch=int(raw) if raw is not None else 12
        except ValueError:
            batch=12
        return max(lane_limit, min(12, max(1, batch)))


def public_feed_env(env, sources, catchup, lane):
    """Only an isolated, live, single-profile collector may use these credentials."""
    key = os.getenv('ARGUS_BRIGHTDATA_KEY','').strip()
    if (key and not catchup and lane=='public-profile' and len(sources)==1
            and env.get('ARGUS_CLOUD_PROVIDERS') == '1'
            and env.get('ARGUS_COLLECTOR_RUNTIME') == 'hostless'
            and sources[0].get('platform') in {'instagram','x','facebook'}
            and sources[0]['platform'] in cloud_platforms()):
        child = {**env, 'ARGUS_BRIGHTDATA_KEY':key}
        for name in ('ARGUS_APIFY_TOKEN','ARGUS_SOURCE_ACTOR_TOKEN'):
            child.pop(name,None)
        if not sources[0].get('_snapshot_only') and 'ARGUS_BRIGHTDATA_QUOTA_KEY' in os.environ:
            child['ARGUS_BRIGHTDATA_QUOTA_KEY']=os.environ['ARGUS_BRIGHTDATA_QUOTA_KEY'].strip()
        return child
    return env


class Child:
    def __init__(self,sources,state,registry,environment,ops,*,clock=time.monotonic,emit=lambda *a,**k:None,
                 catchup=False,concurrency=1,lane='collector'):
        self.sources=sources;self.clock=clock
        self.emit=emit;self.lane=lane
        self.provider_outcomes=ProviderOutcomes()
        self._push_collection_mode='history' if catchup else 'live'
        self.directory=tempfile.TemporaryDirectory(prefix='argus-source-lane-')
        self.root=Path(self.directory.name);self.started=clock()
        ids={source['id'] for source in sources}
        from cursor_journal import CONTAINERS
        state={key:{sid:row for sid,row in value.items() if sid in ids} if key in CONTAINERS else value
               for key,value in state.items()}
        for name,value in [('sources',{'sources':sources,'live_lane':'all','live_order':[s['id'] for s in sources]}),
                           ('cursors',state),('registry',registry)]:
            (self.root/(name+'.json')).write_text(json.dumps(value))
        self.owners={hashlib.sha256(s['id'].encode()).hexdigest():s for s in sources}
        # At most two concurrent lightweight reads in one process.
        workers=max(1,min(int(concurrency),len(sources),2))
        command=[sys.executable,str(ops/'collect/run.py'),'--incremental','--public-page',
            '--telegram-history','--stream-results','--sources',str(self.root/'sources.json'),
            '--cursors',str(self.root/'cursors.json'),'--registry',str(self.root/'registry.json'),
            '--output',str(self.root/'result'),'--sources-per-platform','0','--posts','20',
            '--window-hours','0','--concurrency',str(workers),
            '--batch-seconds','105','--source-timeout','65']
        if lane in {'cloud-http-fallback','browser-native-http','bootstrap-rss','idle-social-http','public-profile'}:
            command.append('--http-only')
        if catchup:
            command.append('--backfill')
            emit('catchup_collector_started',sources=len(sources),mode='backfill',lane=lane)
        try:
            env=environment('hostless-'+uuid.uuid4().hex)
            if lane=='public-profile':
                env=public_feed_env(env,sources,catchup,lane)
            self.proc=subprocess.Popen(command,env=env,
                cwd=ops.parent,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        except BaseException:self.directory.cleanup();raise
        from memory import process_rss_bytes
        emit('collector_process_started',lane=lane,pid=self.proc.pid,selected=len(sources),
             concurrency=workers,catchup=bool(catchup),rss_bytes=process_rss_bytes(self.proc.pid),
             platforms=sorted({s['platform'] for s in sources}))

    def poll(self,schedule):
        for path in sorted((self.root/'result/spool').glob('*.json')):
            source=self.owners.get(path.stem)
            if source is None:raise ValueError('unexpected_spool_file')
            try:
                if path.stat().st_size>MAX_RESULT:raise ValueError('source_result_too_large')
                if schedule.spool_bytes()+path.stat().st_size>MAX_SPOOL:
                    schedule.renew_sources([source],time.time()+600)
                    return False
                payload=json.loads(path.read_bytes())
                if payload['record']['source_id']!=source['id']:raise ValueError('spool_source_mismatch')
                # Classification comes from the parent's actual command, not child
                # output. Mixed live/catchup packages preserve their row modes.
                payload['record']['push_collection_mode']=getattr(self,'_push_collection_mode','unknown')
                if schedule.stage(payload,time.time()):
                    self.provider_outcomes.observe(source['platform'],payload['record'])
            except (ValueError,KeyError,TypeError) as error:
                if str(error)=='result_spool_full':
                    schedule.renew_sources([source],time.time()+600)
                    return False
                category='source_result_too_large' if str(error)=='source_result_too_large' else 'invalid_source_result'
                schedule.quarantine(source,category,time.time())
                self.emit('source_result_quarantined',platform=source['platform'],category=category,
                          checkpoint_advanced=False,rejected_publications=None)
            path.unlink()  # Durable result or explicit failure ledger; no successful cursor on rejection.
        if self.proc.poll() is None and self.clock()-self.started>210:self.stop()
        return self.proc.poll() is not None

    def stop(self):
        if self.proc.poll() is None:
            # SIGTERM first so Playwright/Chromium helpers can exit; then SIGKILL.
            try:os.killpg(self.proc.pid,signal.SIGTERM)
            except ProcessLookupError:pass
            try:self.proc.wait(timeout=3)
            except Exception:
                try:os.killpg(self.proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                try:self.proc.wait(timeout=5)
                except Exception:pass
    def close(self):
        self.stop()
        try:
            rows=self.provider_outcomes.take()
            if rows:self.emit('collector_provider_outcomes',scope='durably_staged_source_attempt_reports',rows=rows)
        finally:self.directory.cleanup()


def admission_group(lane):
    if lane.startswith('telegram-'):return 'telegram'
    if lane.startswith('fast-'):return 'fast'
    if lane.startswith('browser-') or lane in {'cloud-browser','cloud-http-fallback','browser-native-http'}:return 'browser'
    return lane


class Loop:
    def __init__(self,*,schedule,pending,start,deliver,assemble,guard,emit,
                 maintenance=lambda:None,on_delivery=lambda:None,limits=Limits(),
                 clock=time.monotonic,sql_lock=None,can_admit=lambda:True,on_cleanup=lambda:None):
        self.schedule=schedule;self.pending=pending;self.start=start;self.deliver=deliver
        self.assemble=assemble;self.guard=guard;self.emit=emit;self.maintenance=maintenance
        self.on_delivery=on_delivery;self.limits=limits;self.clock=clock
        self.lock=sql_lock or threading.RLock()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='argus-drive')
        self.jobs={};self.future=None;self.item=None;self.kind=None
        self._admission_turn=0;self._served={};self._idle_regular_after=0
        self._profile_next={}
        self._profile_scan_after={}
        self._empty_until={}
        self._history_turn={}
        self._overdue={}
        self._telegram_ready=0
        self._last_browser_lane=None
        self.failures=0;self.retry_at=0;self.next_maintenance=clock()+limits.maintenance_seconds
        self.stopping=False;self.stopped_at=None
        self.extra_drain_used=False
        self.can_admit=can_admit
        self.on_cleanup=on_cleanup
        self._next_storage_report=None
        self._report_storage('after_bootstrap')

    def _report_storage(self,phase):
        # Sample only while the sole Drive executor is idle. Never publish
        # these local diagnostics in monitor.json or affect acknowledgement.
        stats=_index_storage(self.pending)
        if stats:
            try:self.emit('index_storage_status',phase=phase,**stats)
            except Exception:pass

    def stop(self):
        if not self.stopping:self.stopping=True;self.stopped_at=self.clock()

    def tick(self):
        with self.lock:return self._tick()

    def _tick(self):
        self.guard();now=self.clock()
        delivered=False
        for lane,job in list(self.jobs.items()):
            if self.stopping and now-self.stopped_at>=self.limits.shutdown_seconds:job.stop()
            if job.poll(self.schedule):
                # Final atomic spool files may have appeared immediately before exit.
                job.poll(self.schedule)
                self.schedule.release_sources(job.sources)
                code=job.proc.returncode
                started=getattr(job,'started',None)
                elapsed=None if started is None else round(self.clock()-started,2)
                from memory import process_rss_bytes
                self.emit('collector_process_finished',lane=lane,pid=getattr(job.proc,'pid',None),
                          exit_code=code,elapsed_seconds=elapsed,
                          rss_bytes=process_rss_bytes(getattr(job.proc,'pid',-1)),
                          platforms=sorted({s['platform'] for s in job.sources}),
                          selected=len(job.sources))
                job.close();del self.jobs[lane]
                if lane.startswith('telegram-') and len(job.sources)>1:
                    self._telegram_ready=self.clock()+1
                if code:self.emit('collector_batch_interrupted',exit_code=code,lane=lane)
        if self.future is not None and self.future.done():
            kind=self.kind
            try:
                self.future.result()
            except Exception as error:
                code=str(error) if isinstance(error,ValueError) and str(error).isidentifier() else None
                if kind=='delivery':
                    self.failures+=1
                    delay=max(retry_after(error),min(300,2**min(self.failures,8)))
                    self.retry_at=now+delay+random.uniform(0,1)
                    diagnostics={}
                    if isinstance(error,sqlite3.Error):
                        diagnostics=_index_storage(self.pending)
                        sqlite_code=getattr(error,'sqlite_errorcode',None)
                        if type(sqlite_code) is int:diagnostics['sqlite_errorcode']=sqlite_code
                    self.emit('delivery_retry',error_type=type(error).__name__,
                              error_code=archive_index_code(error) or code,
                              retry_seconds=self.retry_at-now,**diagnostics)
                else:
                    self.emit('maintenance_retry',error_type=type(error).__name__,
                              error_code=code,retry_seconds=0)
            else:
                if kind=='delivery':
                    self.pending.acknowledge(self.item)
                    self.on_delivery()
                    if self._next_storage_report is None or now>=self._next_storage_report:
                        self._next_storage_report=now+900
                        self._report_storage('after_verified_delivery')
                    delivered=True
                    self.failures=0;self.retry_at=0
            if kind=='maintenance':
                # Space runs from completion even when maintenance itself was
                # slow. Do not clear the independent post delivery backoff.
                self.next_maintenance=now+self.limits.maintenance_seconds
                self.extra_drain_used=False
            self.future=None;self.item=None;self.kind=None
            if delivered:self.on_cleanup()
        if self.future is None:
            maintenance_due=not self.stopping and now>=self.next_maintenance
            if (maintenance_due and delivered and not self.extra_drain_used
                    and now-self.next_maintenance<120
                    and self.schedule.spool_bytes()>=min(self.limits.delivery_bytes,512*1024)):
                # A backlog of small, text-only results can be minutes old
                # before reaching 4 MiB. Allow just one additional drain.
                # Only a successful ACK admits it, never a retry or shutdown.
                self.extra_drain_used=True
                maintenance_due=False
            if maintenance_due:
                # Reserve one slot on the same fenced writer, even when posts
                # are continuously ready or in their independent retry delay.
                self.kind='maintenance';self.future=self.executor.submit(self.maintenance)
            elif now>=self.retry_at:
                try:
                    self.item=self.pending.prepare()
                    if self.item is None and not self.stopping:
                        self.assemble(self.limits.delivery_bytes)
                        self.item=self.pending.prepare()
                except (ResultSpoolChanged,DeferredPackage) as error:
                    # Only retry explicitly recognized package faults, never a lost
                    # writer fence or a generic database error. Keep the bad package
                    # and its cursor unchanged; a retry need not rebuild the index.
                    self.guard()
                    self.item=None
                    self.failures+=1
                    delay=min(300,2**min(self.failures,8))
                    self.retry_at=now+delay
                    self.emit('delivery_package_deferred',
                              category='spool_identity' if isinstance(error,ResultSpoolChanged) else 'package_validation',
                              retry_seconds=delay,queue_preserved=True)
                if self.item is not None:
                    self.kind='delivery';self.future=self.executor.submit(self.deliver,self.item)
        legacy_recovery=self.item is not None and len(self.item.get('blob',b''))>8*1024**2
        if not self.stopping and not legacy_recovery:
            # Build eligible lanes using the existing caps; actual headroom may
            # permit only one child, so lane order must not always favor Telegram.
            import memory as memory_mod
            mem_level,_measured=memory_mod.pressure_level()
            # Under critical pressure keep only one light lane so delivery can reclaim RAM.
            # Soft-critical keeps one light lane; hard Chromium stays gated.
            telegram_n=0 if mem_level=='critical' else (1 if mem_level=='warn' else self.limits.telegram_sources)
            fast_n=1
            browser_n=0 if mem_level in {'warn','critical'} else self.limits.browser_sources
            # Regular social (instagram/tiktok/x) keeps a slot under warn/soft-critical
            # so the Instagram backlog cannot starve forever behind browser denies.
            try:
                light_ok=self.can_admit(kind='light')
            except TypeError:
                light_ok=mem_level!='critical'
            other_n=0
            if light_ok:
                other_n=self.limits.other_sources if mem_level=='ok' else 1
            # Priority platforms for selective cloud (unpaid until token approved).
            allow=cloud_platforms()
            # Cloud Actor batches are light (no local Chromium) — admit under warn/ok.
            crawlee_base=bool((os.getenv('ARGUS_CRAWLEE_CLOUD_BASE_URL') or '').strip())
            crawlee_token=bool((os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN') or '').strip())
            apify_ready=bool((os.getenv('ARGUS_APIFY_TOKEN') or os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or '').strip())
            crawlee_ready=crawlee_base and crawlee_token
            remote_ready=crawlee_ready or apify_ready
            skip_local_browser=(os.getenv('ARGUS_CLOUD_SKIP_LOCAL_BROWSER','1')=='1'
                                and (crawlee_base or apify_ready)
                                and os.getenv('ARGUS_CLOUD_PROVIDERS')=='1')
            # Pending spool pressure: prefer Drive drain over admitting more collectors.
            try:
                spool=self.schedule.spool_bytes()
            except Exception:
                spool=0
            spool_hot=spool >= MAX_SPOOL // 2
            spool_critical=spool >= (MAX_SPOOL * 3) // 4
            if spool_hot:
                other_n=0 if spool_critical else min(other_n, 1)
                telegram_n=min(telegram_n, 1)
                browser_n=0
                self.emit('pending_spool_backpressure', spool_bytes=spool,
                          max_spool_bytes=MAX_SPOOL, critical=spool_critical)
            lanes=[('telegram-'+str(i),{'fast'},1,{'telegram'},()) for i in range(telegram_n)]
            # Soft-critical RAM can still admit the existing light fast slot.
            # When no dedicated Telegram slot is available, share it through
            # the scheduler's normal per-platform fairness/pacing, not a new
            # process. A surviving dedicated Telegram job retains its turn.
            fast_excluded={'telegram'} if telegram_n or now<self._telegram_ready or any(
                lane.startswith('telegram-') for lane in self.jobs) else ()
            # Reuse a light interpreter for two paced checks with separate
            # result files. Avoid enlarging batches when memory or spool is hot.
            fast_claim=2 if mem_level=='ok' and not spool_hot else 1
            lanes.extend(('fast-'+str(i),{'fast'},fast_claim,None,fast_excluded) for i in range(fast_n))
            cloud=(os.getenv('ARGUS_CLOUD_PROVIDERS')=='1' and bool(allow)
                   and mem_level in {'ok','warn'} and remote_ready and not spool_critical)
            browser_cloud=cloud and bool(allow & {'facebook','threads','vk','ok','whatsapp'})
            other_cloud=cloud and bool(allow & {'x','tiktok','threads','instagram'})
            # Adaptive batch size: shrink under memory/spool pressure to cut pending RAM.
            # Under ok memory raise claim so 1317 sources drain faster via Actor batches.
            browser_claim=1 if spool_hot else (self.limits.cloud_claim_limit(1) if browser_cloud else 1)
            other_claim=1 if spool_hot else (self.limits.cloud_claim_limit(1) if other_cloud else 1)
            if mem_level=='ok' and not spool_hot and remote_ready:
                browser_claim=max(browser_claim, min(8, self.limits.cloud_claim_limit(2)))
                other_claim=max(other_claim, min(8, self.limits.cloud_claim_limit(2)))
            cloud_browser_plats=allow & {'facebook','threads','vk','ok','whatsapp'}
            # A configured-only Oracle cannot justify launching Chromium, but it
            # must not silence existing anonymous HTTP adapters. The child
            # suppresses Chromium on the narrowly matching social platforms.
            if (browser_cloud or skip_local_browser) and cloud_browser_plats:
                browser_n=0
                if browser_cloud:
                    remote_lane=('cloud-browser',{'browser'},browser_claim,cloud_browser_plats,())
                    native_lane=('browser-native-http',{'browser'},1,None,cloud_browser_plats)
                    # Share one process slot. A busy cloud platform must still
                    # leave turns for sources outside its configured allowlist.
                    if self._last_browser_lane=='cloud-browser':
                        lanes.extend((native_lane,remote_lane))
                    else:
                        lanes.extend((remote_lane,native_lane))
                elif crawlee_base and not remote_ready and mem_level in {'ok','warn'} and not spool_critical:
                    lanes.append(('cloud-http-fallback',{'browser'},1,None,()))
            else:
                lanes.extend(('browser-'+str(i),{'browser'},browser_claim,None,()) for i in range(browser_n))
            idle_regular=None
            if other_n:
                # Rotate scarce Free-tier slots so IG (628) cannot starve X/OK/TikTok/
                # Threads/RuTube. Cloud batches still raise claim size when ready.
                tick=int(time.time()//20)
                starved={'x','ok','tiktok','threads','rutube'}
                hard_cloud=allow & starved if cloud else starved
                if tick%5==0 and hard_cloud:
                    lanes.append(('priority-social',{'regular'},other_claim,hard_cloud,()))
                    lanes.append(('instagram',{'regular'},max(1, other_claim//2 or 1),{'instagram'},()))
                elif tick%5 in {1,3}:
                    lanes.append(('instagram',{'regular'},other_claim,{'instagram'},()))
                    lanes.append(('other',{'regular'},other_claim,None,{'instagram'}|starved))
                    idle_platforms=hard_cloud | {'x','tiktok'}
                    if now>=self._idle_regular_after:
                        # The priority lane is absent in this phase. Use the
                        # same slot only after all normal lanes have had a turn.
                        idle_regular=('other',{'regular'},1,idle_platforms,())
                else:
                    lanes.append(('other',{'regular'},other_claim,None,{'instagram'}))
                    lanes.append(('instagram',{'regular'},other_claim,{'instagram'},()))
                    if hard_cloud:
                        lanes.append(('priority-social',{'regular'},1,hard_cloud,()))
            # Periodic coverage signal for 5/30/60m audits (due/overdue by platform).
            if int(now)//60 != getattr(self,'_coverage_minute',None):
                self._coverage_minute=int(now)//60
                try:
                    coverage=self.schedule.metrics(time.time())
                    self._overdue={k:v['overdue_5m'] for k,v in coverage['platform_queues'].items()}
                    self.emit('schedule_coverage',**coverage)
                except Exception as error:
                    self._overdue={}
                    self.emit('schedule_coverage_failed',error_type=type(error).__name__)
            # Least-recently started group gets the next scarce slot. Stable
            # ties retain policy order, including the existing regular lane
            # phases. Empty claims, denied gates and active jobs earn no turn.
            lanes.sort(key=lambda spec:self._served.get(admission_group(spec[0]),0))
            if idle_regular is not None:lanes.append(idle_regular)
            light_backlog=sum(self._overdue.get(p,0) for p in
                ('telegram','youtube','max','rutube','yandex','mailru','rss'))>=MAX_SPOOL//MAX_RESULT
            # Stay serial at warning pressure. A second HTTP check in
            # the same process saves an interpreter startup, never a lease.
            # Require a full light-reader reserve plus room for two results.
            used=_measured.get('container_bytes')
            ceiling=_measured.get('container_limit_bytes')
            reuse=(mem_level=='warn' and light_backlog and not spool_hot
                   and isinstance(used,int) and isinstance(ceiling,int) and 0<used<ceiling
                   and min(ceiling,memory_mod.DEFAULT_BUDGET_BYTES)-used
                       >=memory_mod.LIGHT_RESERVE_BYTES+2*MAX_RESULT)
            for spec in lanes:
                lane,classes,limit,platforms,excluded=spec
                job_slot='cloud-browser' if lane=='browser-native-http' else lane
                if job_slot in self.jobs:continue
                # Amortize cold interpreter starts during measured backlogs.
                # A grouped Telegram lane owns all its paced starts. Never run
                # a peer child beside it, even across memory transitions.
                group=admission_group(lane)
                boost=(mem_level=='ok' and not spool_hot and self._history_turn.get(group,0)%4!=3)
                telegram_batch=False
                if group=='telegram':
                    peers=[j for k,j in self.jobs.items() if k.startswith('telegram-')]
                    if now<self._telegram_ready or any(len(j.sources)>1 for j in peers):continue
                    if (boost or reuse) and self._overdue.get('telegram',0)>=6:
                        if peers or any(any(s.get('platform')=='telegram' for s in j.sources)
                                        for k,j in self.jobs.items() if k.startswith('fast-')):continue
                        telegram_batch=True
                        limit=2 if reuse else 3
                elif group=='fast' and reuse and sum(self._overdue.get(p,0)>0 for p in
                        ('youtube','max','rutube','yandex','mailru','rss'))>=2:
                    limit=2
                elif group=='fast' and boost and sum(self._overdue.get(p,0)>0 for p in
                        ('youtube','max','rutube','yandex','mailru','rss'))>=3:
                    limit=3
                elif (light_backlog and lane in {'other','priority-social'} and 'tiktok' not in excluded
                      and (platforms is None or 'tiktok' in platforms)):
                    # Both lanes may target the same serial TikTok reader.
                    # Keep one paced owner and avoid reserving the entire
                    # spool for sequential work. The grouped browser and
                    # Instagram actors keep their existing batch limits.
                    limit=min(limit,2)
                    if any(s.get('platform')=='tiktok' for k,j in self.jobs.items()
                           if k in {'other','priority-social'} for s in j.sources):
                        excluded=set(excluded)|{'tiktok'}
                        if platforms and not set(platforms)-excluded:continue
                kind='browser' if ('browser' in classes and lane.startswith('browser-') and lane!='browser-native-http') else 'light'
                try:
                    admitted=self.can_admit(kind)
                except TypeError:
                    admitted=self.can_admit()
                if not admitted:
                    if kind=='browser':
                        continue
                    break
                # pace=True spaces native readers; selective cloud batches need
                # several same-platform sources in one claim.
                if spec is idle_regular:self._idle_regular_after=now+10
                use_pace=(spec is idle_regular or lane=='browser-native-http' or not (
                    (browser_cloud and 'browser' in classes) or (other_cloud and 'regular' in classes)))
                claim_platforms=platforms if isinstance(platforms,set) or platforms is None else set(platforms)
                # A single isolated public profile in an existing slot.
                # No additional child, no API key in native or mixed batches.
                profile={'instagram':'instagram','priority-social':'x','cloud-browser':'facebook'}.get(lane)
                # Suppress only the identical empty claim for a few seconds.
                # Include platform filters, phase and pacing mode in the key.
                slot=(lane,None if platforms is None else frozenset(platforms),frozenset(excluded),use_pace)
                if now<self._empty_until.get(slot,0):continue
                sources=[]
                ready_profiles=set()
                if (lane in {'instagram','priority-social','cloud-browser','other'}
                        and os.getenv('ARGUS_CLOUD_PROVIDERS')=='1' and mem_level in {'ok','warn'}
                        and not spool_critical and os.getenv('ARGUS_BRIGHTDATA_KEY','').strip()):
                    from brightdata_live import INTERVALS
                    ready_profiles={p for p in INTERVALS if p in allow and p not in excluded
                                    and (claim_platforms is None or p in claim_platforms)
                                    and now>=self._profile_next.get(p,0)}
                if profile in ready_profiles and now>=self._profile_scan_after.get(profile,0):
                    sources=self.schedule.claim(time.time(),limit=1,classes=classes,platforms={profile},
                                                exclude_platforms=excluded,pace=True,public_profile=True)
                    # Throttle redundant SQL scans, never a newly eligible lease.
                    if not sources:self._profile_scan_after[profile]=now+90
                profile_job=bool(sources)
                if not sources:
                    opts={'telegram_batch':True} if telegram_batch else {}
                    if ready_profiles:opts['profile_if_first']=ready_profiles
                    sources=self.schedule.claim(time.time(),limit=limit,classes=classes,
                                                platforms=claim_platforms,exclude_platforms=excluded,pace=use_pace,
                                                **opts)
                if not sources and light_backlog and lane in {'instagram','other','priority-social'}:
                    self._empty_until[slot]=now+3
                if sources:
                    self._empty_until.pop(slot,None)
                    from catchup import catchup_for_lane
                    if len(sources)==1:
                        selected=sources[0]['platform']
                        if sources[0].pop('_profile_turn',False) and selected in ready_profiles:
                            profile_job=True
                        if sources[0].get('_snapshot_only') and selected in allow:
                            profile_job=True
                        elif profile_job:
                            self._profile_next[selected]=now+INTERVALS[selected]+5
                    catchup=not profile_job and catchup_for_lane(classes,memory_level=mem_level)
                    # Recovery should not monopolise the live-only readers.
                    # First visit is live. Keep every fourth turn for history
                    # with the same leases, admission and provider ceilings.
                    group=admission_group(lane)
                    if catchup:
                        turn=self._history_turn.get(group,0)+1
                        self._history_turn[group]=turn
                        catchup=turn%4==0
                    # Pair distinct fast sources only. The per-host pacing
                    # check and per-source deadlines still apply in run.py.
                    paired=(lane.startswith('fast-') and not catchup and not spool_hot
                            and 2<=len(sources)<=3
                            and len({s['platform'] for s in sources})==len(sources)
                            and all(s['platform'] in {'youtube','rss','mailru','max','rutube','yandex'}
                                    for s in sources))
                    concurrency=2 if mem_level=='ok' and (paired or (
                        platforms=={'telegram'} and len(sources)>1 and self.limits.telegram_sources>=2)) else 1
                    try:
                        # Selective cloud must not strand a due native X/TikTok
                        # source; the existing paced idle slot stays HTTP-only.
                        child_lane=('idle-social-http' if spec is idle_regular and cloud
                                    and sources[0]['platform'] not in hard_cloud else lane)
                        if profile_job:child_lane='public-profile'
                        self.jobs[job_slot]=self.start(sources,catchup=catchup,concurrency=concurrency,lane=child_lane)
                    except TypeError:
                        # Older start() callables (tests) only accept sources.
                        self.jobs[job_slot]=self.start(sources)
                    except BaseException:
                        self.schedule.release_sources(sources);raise
                    if job_slot=='cloud-browser':self._last_browser_lane=lane
                    self._admission_turn+=1
                    self._served[admission_group(lane)]=self._admission_turn
                    self.emit('collection_started',lane=lane,selected=len(sources),
                              platforms=sorted({s['platform'] for s in sources}),
                              memory_level=mem_level,catchup=catchup)
        return not self.stopping or bool(self.jobs) or self.future is not None

    def close(self):
        try:
            for job in self.jobs.values():
                try:
                    job.stop();job.poll(self.schedule);self.schedule.release_sources(job.sources)
                except Exception as error:
                    self.emit('collector_cleanup_failed',error_type=type(error).__name__,checkpoint_advanced=False)
                finally:job.close()
        finally:
            # Do not release writer ownership while an upload may still commit.
            self.executor.shutdown(wait=True,cancel_futures=True)


class FencedStore:
    def __init__(self,store,guard,lock):self.store=store;self.guard=guard;self.lock=lock
    def __getattr__(self,name):return getattr(self.store,name)
    def put(self,*args,**kwargs):
        with self.lock:self.guard()
        return self.store.put(*args,**kwargs)
    def json(self,*args,**kwargs):
        with self.lock:self.guard()
        return self.store.json(*args,**kwargs)
