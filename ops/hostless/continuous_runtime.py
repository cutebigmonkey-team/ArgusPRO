"""Hostless integration: one fenced writer, bounded collectors, disposable index."""
from contextlib import contextmanager
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from continuous import Child,FencedStore,Limits,Loop
from indexed_journal import IndexedFeedJournal
from schedule_store import ScheduleStore
from serialized_db import Connection
from control import Control,apply_catalog
from comment_maintenance import CommentMaintenance
from startup import Startup,StartupCheckFailed,error_type,known_code

# Hostless always uses the in-repo schema-locked registry. Do not depend on
# ARGUS_REGISTRY_SOURCE / JSONBin being present in the Hostless Environment.
HOSTLESS_REGISTRY_SOURCE='builtin'


def instagram_apify_configured():
    """Static live fallback configuration only. No source, ledger or Actor requests."""
    import cloud_provider_chain as chain
    from apify_instagram_pilot import BASE, FLAG
    token = os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or os.getenv('ARGUS_APIFY_TOKEN') or ''
    return bool(chain.enabled() and token.strip() and os.getenv(FLAG, '1') == '1'
                and 'instagram' in chain.selective_platforms() and chain.apify_base() == BASE
                and chain.max_usd_per_run('instagram') > 0 and chain.apify_budget() > 0
                and chain.apify_monthly_usd_budget() > 0 and chain.apify_reserve_usd() > 0)


def load_hostless_registry(w):
    """Load the Hostless collector registry with an explicit builtin source."""
    source=HOSTLESS_REGISTRY_SOURCE
    w.emit('registry_loading',registry_source=source)
    try:
        load=getattr(w,'load_registry',None)
        if callable(load):
            registry=load(source=source)
        else:
            from registry import load_registry as load_fn
            registry=load_fn(source=source)
    except Exception as error:
        # Safe identifiers only: never emit credential, URL or driver text.
        w.emit('registry_load_failed',registry_source=source,
               error_code='registry_load_failed',error_type=error_type(error))
        raise
    w.emit('registry_loaded',registry_source=source,
           collectors=len(registry.get('collectors',[])))
    return registry


def open_journal(dsn,schema,*,emit=lambda *args,**kwargs:None,stop=None):
    # Keep the pinned session-lock implementation; never reconnect or steal locks.
    from session_store import open_session
    return open_session(dsn,schema,emit,stop.wait if stop is not None else time.sleep)


@contextmanager
def _timed_pipeline(emit,phase,*,clock=time.monotonic):
    """Emit low-volume phase timing without exposing data or changing policy."""
    start=clock()
    try:
        yield
    except Exception as error:
        emit('pipeline_phase_finished',phase=phase,elapsed_ms=round((clock()-start)*1000),
             status='error',error_type=error_type(error))
        raise
    else:
        emit('pipeline_phase_finished',phase=phase,elapsed_ms=round((clock()-start)*1000),
             status='ok')


def _bootstrap_stage(w,store,lock,journal,guard,registry):
    from bootstrap_stage import BootstrapStage, eligible_sources, native_environment
    from cursor_journal import CursorJournal
    from memory import can_admit, pressure_level
    from pg_space import inventory

    db=Connection(journal.db.connection,lock)
    schedule=ScheduleStore(db,initialize=False)
    # Existing reconciled scheduler only; no schema, catalog, settings or cursor write.
    row=schedule.execute('SELECT value FROM runtime_control WHERE id=1').fetchone()
    if not row:return None
    shipped=w.shipped_catalog()
    merged=w.merge_catalog(shipped,store.read_json('sources.json') or {'sources':[]})
    catalog=apply_catalog(merged,json.loads(row['value']))
    cursor=CursorJournal(store)
    allowed=eligible_sources(catalog,cursor.state,registry)

    def start(sources):
        return Child(sources,cursor.state,registry,native_environment(w.collector_environment),w.OPS,
                     emit=w.emit,concurrency=1,lane='bootstrap-rss')

    pg_sample=[-10,None]
    def ready():
        if pressure_level()[0]!='ok' or not can_admit(kind='light'):
            return False
        now=time.monotonic()
        if now-pg_sample[0]>=5:
            pg_sample[:]=[now,inventory(db)['admit_collectors']]
        return pg_sample[1] is True

    return BootstrapStage(schedule=schedule,guard=guard,allowed=allowed,start=start,ready=ready,repeat=True,
                          verify_cursor=cursor.verify,emit=w.emit,stopped=w.STOP_REQUESTED.is_set)


def run(w):
    phases=Startup(w.emit)
    with phases.phase('cloud_environment'):
        from runtime_policy import require_cloud
        require_cloud()
    with phases.phase('configuration'):
        mode=os.getenv('ARGUS_RUNTIME_MODE','preflight')
        if mode not in ('preflight','collect'):raise ValueError('invalid_runtime_mode')
        from registry import required_registry_env
        required=('ARGUS_DRIVE_OAUTH','ARGUS_DRIVE_FOLDER_ID','DATABASE_URL')+required_registry_env(HOSTLESS_REGISTRY_SOURCE)
        if any(not os.getenv(key) for key in required):raise StartupCheckFailed('configuration_missing')
        limits=Limits.environment()
    if mode=='collect':
        with phases.phase('archive_writer_cutover'):
            if os.getenv('ARGUS_ARCHIVE_WRITER_OWNER')!='hostless':
                raise StartupCheckFailed('archive_writer_cutover_not_confirmed')
    os.environ['ARGUS_ANONYMOUS_ONLY']='1'
    lock=threading.RLock()
    store=None;journal=None;feed=None;loop=None;comments=None;warm_cache=None
    def guard():
        with lock:journal.check_session()
    try:
        with phases.phase('archive_access'):
            store=w.from_environment();store.assert_private()
        with phases.phase('registry_load'):
            registry=load_hostless_registry(w)
        # Preflight is genuinely read-only: the journal constructor itself does DDL.
        if mode=='preflight':
            with phases.phase('preflight_archive_read'):
                from publish import load_base_snapshot
                count=0
                def consume(row):
                    nonlocal count
                    count+=1
                load_base_snapshot(store,item_consumer=consume)
            w.emit('startup_completed',mode='preflight',database_session='not_acquired',
                   registry_source=HOSTLESS_REGISTRY_SOURCE)
            w.emit('preflight_ok',mode='preflight',base_posts=count,tls='verify-full',
                   registry_source=HOSTLESS_REGISTRY_SOURCE);return
        with phases.phase('database_session'):
            schema='argus_drive_'+hashlib.sha256(store.root.encode()).hexdigest()[:24]
            journal=open_journal(os.getenv('ARGUS_DATABASE_SESSION_URL') or os.environ['DATABASE_URL'],schema,
                                 emit=w.emit,stop=w.STOP_REQUESTED)
            guard()
        fenced=FencedStore(store,guard,lock)
        bootstrap=None
        bootstrap_untried=os.getenv('ARGUS_BOOTSTRAP_STAGE_RSS')=='1'
        with phases.phase('archive_index_initialization'):
            # Constructor reads verified Drive data into disposable local files only.
            # Heartbeat progress so long Drive→SQLite bootstrap is not silent.
            boot={'t0':time.monotonic(),'rows':0}
            def index_observe(phase,**fields):
                nonlocal bootstrap,bootstrap_untried
                if phase=='index_bootstrap_progress' and bootstrap_untried:
                    bootstrap_untried=False
                    try:bootstrap=_bootstrap_stage(w,store,lock,journal,guard,registry)
                    except Exception as error:
                        w.emit('bootstrap_collection_unavailable',error_type=error_type(error))
                if bootstrap is not None and phase=='index_bootstrap_progress':
                    try:bootstrap.pump()
                    except Exception as error:
                        try:bootstrap.close()
                        except Exception:pass
                        bootstrap=None
                        w.emit('bootstrap_collection_unavailable',error_type=error_type(error))
                elapsed=round((time.monotonic()-boot['t0'])*1000)
                if phase=='index_bootstrap_progress':
                    boot['rows']=int(fields.get('rows') or boot['rows'])
                    w.emit('index_bootstrap_progress',elapsed_ms=elapsed,
                           rows=boot['rows'],pages=int(fields.get('pages') or 0),
                           **{key:value for key,value in fields.items() if key not in ('rows','pages') and type(value) is int})
                    return
                if phase in ('index_storage_configuration','index_storage_last_progress','index_bootstrap_replay'):
                    w.emit(phase,elapsed_ms=elapsed,**{key:value for key,value in fields.items() if type(value) is int})
                    return
                w.emit('memory_phase',phase=phase,elapsed_ms=elapsed,
                       rows=boot['rows'],**w.measurement())
            warm_options={}
            if os.getenv('ARGUS_WARM_INDEX_READ')=='1':
                from warm_index_drive import from_environment as open_warm_cache
                def read_only_warm_guard():
                    guard()
                    raise ValueError('warm_runtime_read_only')
                guard()
                try:
                    warm_cache=open_warm_cache(archive_root=store.root,write_guard=read_only_warm_guard)
                except Exception as error:
                    # Optional credentials/configuration cannot block verified canonical replay.
                    w.emit('warm_index_configuration_unavailable',error_type=error_type(error))
                if warm_cache is not None:
                    warm_options={'warm_read':True,'warm_cache':warm_cache}
            try:feed=IndexedFeedJournal(fenced,observe=index_observe,restore_cursors=False,**warm_options)
            finally:
                if bootstrap is not None:
                    try:bootstrap.close()
                    except Exception as error:
                        w.emit('bootstrap_collection_unavailable',error_type=error_type(error))
            if w.os.environ.get('ARGUS_FEED_COMPACTION_DIAGNOSTICS')=='1':
                def report_compaction(event,**fields):
                    # Diagnostics must never affect the existing archive writer.
                    try:w.emit(event,**fields)
                    except Exception:pass
                feed.compaction_observe=report_compaction
        with phases.phase('cursor_restoration'):
            feed.restore_cursors()
        with phases.phase('journal_verification'):
            guard();feed.verify_head();feed.cursor.verify()
        with phases.phase('source_configuration'):
            shipped=w.shipped_catalog()
            remote=w.with_submissions(store,store.read_json('sources.json') or {'sources':[]})
            from archive_source_roster import site_roster
            def reconcile_roster(remote):
                return site_roster(remote['sources'],w.merge_catalog(shipped,remote),feed.index.source_index.groups(),
                                   (feed.verified_state or {}).get('incremental_polling',{}))
            merged,initial_roster=reconcile_roster(remote)
            prior_monitor=store.read_json('monitor.json') or {}
        db=Connection(journal.db.connection,lock)
        # Roll back scheduler/comments initialization if ANY later startup phase
        # fails. No archive compaction, command processing or pending recovery here.
        with phases.phase('runtime_state_initialization'), db.transaction():
            guard()
            with phases.phase('scheduler_initialization'):
                schedule=ScheduleStore(db)
            pending=w.Pending(journal,schedule,feed)
            prior_delivery=prior_monitor.get('runtime',{}).get('last_successful_delivery')
            if prior_delivery:
                try:
                    if w.datetime.fromisoformat(prior_delivery.replace('Z','+00:00'))<=w.datetime.now(w.timezone.utc):
                        pending.last_delivery=prior_delivery
                except (ValueError,TypeError,AttributeError):pass
            comments=CommentMaintenance(db,feed,w.emit,guard)
            control=Control(schedule)
            _,settings=control.current()
            catalog=apply_catalog(merged,settings)
            state=feed.verified_state
            enabled={row['platform'] for row in registry['collectors'] if row['enabled']}
            with phases.phase('source_registry_reconciliation'):
                schedule.sync(catalog,state,enabled)
                from cloud_provider_chain import free_recovery_platforms
                resumed=schedule.resume_free_readers(time.time(),free_recovery_platforms() & enabled)
                if resumed:w.emit('free_reader_recovery_scheduled',sources=resumed)
            feed.catalog=catalog
            last_report={'run_id':'startup','updated_at':w.datetime.now(w.timezone.utc).isoformat(),
                         'sources':[],'new_to_archive':0,'incremental':True}
            control.site_roster=initial_roster
            shared={'state':state,'catalog':catalog,'registry':registry,'refresh':False,
                    'site_roster':initial_roster,'roster_history':[(time.time(),initial_roster)]}

            from provider_outcomes import BudgetPause
            budget_pause=BudgetPause()

            def child_event(event,**fields):
                if event=='collector_provider_outcomes':
                    budget_pause.observe(fields['rows'])
                w.emit(event,**fields)

            def reader_environment(run_id):
                return budget_pause.environment(w.collector_environment(run_id))

            from appwrite_discovery import LinkInbox
            appwrite_inbox=LinkInbox(w.emit)

            def start(sources, catchup=False, concurrency=1, lane='collector'):
                from syndication_feed import attach
                enabled_now={r['platform'] for r in shared['registry']['collectors'] if r['enabled']}
                sources=attach(sources,shared['catalog'],enabled_now)
                sources=appwrite_inbox.attach(sources,enabled_now,catchup)
                return Child(sources, shared['state'], shared['registry'], reader_environment, w.OPS,
                             emit=child_event, catchup=catchup, concurrency=concurrency, lane=lane)

            def assemble(max_bytes):
                with tempfile.TemporaryDirectory(prefix='argus-delivery-package-') as temporary:
                    started=time.monotonic()
                    batch=w.assemble(schedule,Path(temporary),max_bytes=max_bytes)
                    if batch:
                        package,report=batch;pending.stage(package,report)
                        w.emit('package_staged',run_id=report['run_id'],selected=len(report['sources']),
                               elapsed_ms=round((time.monotonic()-started)*1000))

            def delivery(item):
                with _timed_pipeline(w.emit,'post_drive_publish'):
                    pending.publish(fenced,item)
                return item['report']

            def on_delivery():
                nonlocal last_report
                # CursorJournal publishes a replacement after durable readback.
                # Children serialize only their assigned rows and never mutate this snapshot.
                if feed.verified_state is not None:shared['state']=feed.verified_state
                last_report=copy.deepcopy(loop.item['report'])
                comments.dirty(row['id'] for row in feed.changed)
                if feed.reconciled:
                    comments.rescan();feed.reconciled=False

            def maintenance():
                nonlocal last_report
                guard()
                if getattr(feed,'invalid',False):
                    # Pending retry owns reconciliation; maintenance must not publish stale state.
                    return
                # Give comments their slot before optional compaction/control
                # work. Both paths still share the single fenced Drive writer.
                try:
                    with _timed_pipeline(w.emit,'comment_maintenance'):
                        comments.step(shared['catalog']['sources'])
                        if comments.comments is not None and comments.status!='degraded':
                            guard()
                            space=pg_inventory(db)
                            shared['pg']=space
                            if space['admit_comment_bodies'] or space['prefer_reclaim']:
                                comments.comments.tick(w.emit)
                            # Always attempt Drive archival/purge while holding the writer lock.
                            comments.comments.publish(fenced)
                            if space['prefer_reclaim']:
                                w.emit('pg_reclaim_preferred',level=space['level'],utilization=space['utilization'])
                except Exception as error:
                    guard();w.emit('comments_cycle_failed',error_type=error_type(error))
                try:
                    with _timed_pipeline(w.emit,'feed_derived_maintenance'), comments.feed_work():
                        feed.maintenance(last_report,runtime=shared.get('runtime'))
                except ValueError as error:
                    # Known archive compaction/checkpoint codes must not park the
                    # sole Drive executor behind maintenance_retry storms.
                    code=str(error) if str(error).isidentifier() else 'maintenance_value_error'
                    w.emit('maintenance_skipped',error_code=code,error_type='ValueError')
                    if code not in {
                        'compaction_readback','feed_compaction_required','cursor_compaction_readback',
                        'feed_checkpoint_mismatch','feed_checkpoint_inside_page','feed_recovery_checkpoint_mismatch',
                        'feed_changed_during_recovery','analytics_snapshot_too_large','analytics_readback_failed',
                        'analytics_pointer_readback_failed','analytics_deferred_until_delivery',
                    }:
                        raise
                try:
                    remote=w.with_submissions(fenced,fenced.read_json('sources.json') or {'sources':[]})
                    fresh_registry=load_hostless_registry(w)
                    merged,fresh_roster=reconcile_roster(remote)
                    control.site_roster=fresh_roster
                    if fresh_roster!=shared['site_roster']:
                        shared['site_roster']=fresh_roster
                        at=time.time()
                        history=shared['roster_history']+[(at,fresh_roster)]
                        while len(history)>1 and history[1][0]<at-3900:history.pop(0)
                        shared['roster_history']=history
                    control.sync(fenced,merged)
                    _,settings=control.current()
                    updated=apply_catalog(merged,settings)
                    catalog_changed=updated!=shared['catalog']
                    if catalog_changed:comments.rescan()
                    # Acknowledgement already updates each leased row in SQL.
                    # Reload all Drive pages, but reconcile the scheduler only
                    # after a catalog, setting, or collector registry change.
                    if catalog_changed or fresh_registry!=shared['registry']:
                        shared['refresh']=True
                    shared['catalog']=updated;shared['registry']=fresh_registry;feed.catalog=updated
                    control.publish(fenced,schedule,fresh_registry)
                except Exception as error:
                    guard();w.emit('control_sync_failed',error_type=type(error).__name__)
                return True

            from pg_space import AdmissionProbe
            admission_disk=AdmissionProbe(db)
            next_pressure_notice={}
            def can_admit(kind='any'):
                memory = __import__('memory')
                level, measured = memory.pressure_level()
                shared['memory_level'] = level
                if not memory.can_admit(kind=kind):
                    now=time.monotonic()
                    if now>=next_pressure_notice.get(kind,0):
                        next_pressure_notice[kind]=now+60
                        cold=memory.cold_file_bytes()
                        advised=(kind=='light' and cold is not None and cold>=memory.LIGHT_RESERVE_BYTES
                                 and feed.index.release_cached_pages())
                        w.emit('memory_admission_denied', kind=kind, memory_level=level,
                               container_bytes=measured.get('container_bytes'),
                               container_limit_bytes=measured.get('container_limit_bytes'),
                               process_tree_bytes=measured.get('process_tree_bytes'),
                               child_processes=measured.get('child_processes'),
                               cold_file_bytes=cold,archive_cache_advised=advised)
                    # Only a fresh measurement in a later tick can admit a child.
                    return False
                try:
                    shared['pg'] = admission_disk.snapshot()
                except Exception as error:
                    w.emit('pg_space_probe_failed', error_type=error_type(error))
                    return False
                if not shared['pg']['admit_collectors']:
                    w.emit('pg_backpressure', level=shared['pg']['level'],
                           utilization=shared['pg']['utilization'], admit_collectors=False)
                    return False
                return True

            with phases.phase('pipeline_initialization'):
                loop=Loop(schedule=schedule,pending=pending,start=start,deliver=delivery,
                          assemble=assemble,guard=guard,emit=w.emit,maintenance=maintenance,
                          on_delivery=on_delivery,limits=limits,sql_lock=lock,
                          can_admit=can_admit,
                          on_cleanup=lambda:w.emit('memory_reclaimed',phase='after_verified_delivery',**w.release_memory()))
        # Disk probes must run AFTER the init transaction commits. A missing
        # comment table probe that raised 42P01 used to abort the open txn and
        # silently roll back all runtime_* DDL, then crash recovery with 42P01.
        from pg_space import configure_autovacuum, inventory as pg_inventory
        configure_autovacuum(db)
        shared['pg']=pg_inventory(db)
        w.emit('pg_space_status',**{k:shared['pg'][k] for k in
               ('used_bytes','capacity_bytes','utilization','level','admit_collectors')})
        from catchup import catchup_active
        prior_paused=os.getenv('ARGUS_PRIOR_HOSTLESS_DB_PAUSED','')=='1'
        if prior_paused:
            # Old Hostless DB kept PAUSED on purpose; its SQL pending/spool is
            # unreadable until that instance resumes. Drive cursors + catchup
            # cover public posts; do not delete the paused database.
            w.emit('pg_orphan_hostless_pending',known=False,
                   policy='retain_paused_hostless_db;recover_public_via_drive_and_catchup')
        w.emit('startup_completed',mode='collect',pipeline='continuous',
               registry_source=HOSTLESS_REGISTRY_SOURCE,catchup_active=catchup_active(),
               prior_hostless_db_paused=prior_paused)
        # Secret-free readiness for the seven-platform cloud fallback chain.
        try:
            from cloud_provider_chain import (
                enabled as cloud_enabled, crawlee_base, actor_id, apify_budget,
                apify_monthly_usd_budget, apify_primary_platforms,
            )
            crawlee=bool(crawlee_base() and os.getenv('ARGUS_CRAWLEE_CLOUD_TOKEN'))
            apify=bool((os.getenv('ARGUS_APIFY_TOKEN') or os.getenv('ARGUS_SOURCE_ACTOR_TOKEN') or '').strip())
            actors={p:bool(actor_id(p, provider='apify')) for p in ('facebook','tiktok','x','vk','ok','threads')}
            primary=sorted(p for p in apify_primary_platforms() if p in {
                'facebook','x','vk','ok','threads','tiktok',
            })
            w.emit('cloud_providers_status',enabled=cloud_enabled(),crawlee_configured=crawlee,
                   apify_configured=apify,daily_apify_run_budget=apify_budget() if apify else 0,
                   monthly_apify_usd_budget=apify_monthly_usd_budget() if apify else 0,
                   apify_primary=primary,
                   actors_configured=actors,
                   instagram_apify=instagram_apify_configured(),
                   instagram_apify_scope='live_fallback_configuration_only')
        except Exception as error:
            w.emit('cloud_providers_status',enabled=False,error_type=type(error).__name__)
        w.emit('preflight_ok',mode='collect',tls='verify-full',archive_posts=feed.index.count(),
               source_count=len(catalog['sources']),pipeline='continuous',
               registry_source=HOSTLESS_REGISTRY_SOURCE)
        # Recovery is a durable runtime operation, not an initialization check.
        # Failure leaves its existing retry package intact and does not bypass fencing.
        w.emit('runtime_recovery_started')
        try:
            from pending_recovery import recover
            if not recover(w,fenced,journal,feed):
                w.emit('worker_shutdown',pending_preserved=True);return
            schedule.release_abandoned()
            shared['state']=feed.verified_state
            if shared['state']!=state:
                schedule.sync(catalog,shared['state'],enabled)
            del state
            comments.dirty(row['id'] for row in feed.changed)
        except Exception as error:
            w.emit('runtime_recovery_failed',error_code=known_code(error) or 'pending_recovery_failed',
                   error_type=error_type(error))
            raise
        w.emit('runtime_recovery_completed')
        next_metrics=0
        # An operator-provided SHA can outlive a release. Include an independent
        # digest of the running image once per process, never on the hot path.
        runtime_digest=w.runtime_fingerprint()
        from utilization import Utilization
        utilization=Utilization()
        last_cycle_end=int(time.time())//300*300
        public_comment_polling=os.getenv('ARGUS_PUBLIC_COMMENT_POLLING','1')=='1'
        def can_poll_public_comments():
            memory=__import__('memory')
            if getattr(feed,'invalid',False) or memory.pressure_level()[0]!='ok' or not memory.can_admit(kind='light'):
                return False
            try: shared['pg']=admission_disk.snapshot()
            except Exception as error:
                w.emit('pg_space_probe_failed',error_type=error_type(error))
                return False
            return shared['pg']['admit_comment_bodies']
        while True:
            if w.STOP_REQUESTED.is_set():loop.stop()
            if next_metrics==0:
                with phases.phase('pipeline_admission'):
                    admitted=loop.tick()
                if not admitted:break
            elif not loop.tick():break
            with lock:
                if shared['refresh']:
                    schedule.sync(shared['catalog'],shared['state'],
                                  {r['platform'] for r in shared['registry']['collectors'] if r['enabled']})
                    shared['refresh']=False
                # Only the supervisor under the shared SQL lock can start
                # a native child. During maintenance it may do so solely after
                # comment publication, while the writer builds feed projections.
                # Leave 15 seconds clear before a new regular maintenance pass.
                if public_comment_polling and (comments.feed_only.is_set() or loop.next_maintenance-loop.clock()>15):
                    comments.poll_public(can_poll_public_comments,maintenance_active=loop.kind=='maintenance',
                                         stopping=loop.stopping)
                now=time.monotonic()
                if now>=next_metrics:
                    from check_metrics import summarize
                    package_age=pending.age_seconds()
                    try:shared['pg']=pg_inventory(db)
                    except Exception:pass
                    mem_level, mem = __import__('memory').pressure_level()
                    windows=summarize(schedule.execute,time.time())
                    cycle_end=int(time.time())//300*300
                    from check_metrics import roster_at_end,site_cycle
                    retained={r['end_epoch']:r for r in control.site_cycles if r['end_epoch']>cycle_end-3600}
                    pending_ends=set(range(max(last_cycle_end+300,cycle_end-3300),cycle_end+1,300))
                    pending_ends.update(retained.keys() & schedule.changed_cycles)
                    schedule.changed_cycles.intersection_update(pending_ends | {cycle_end+300})
                    for end in sorted(pending_ends):
                        roster,entered,removed,complete=roster_at_end(shared['roster_history'],end-300,end)
                        try:
                            summary,details=site_cycle(schedule.execute,roster,end,entered)
                            details.update(roster_observed_full_window=complete,changed_members=entered,removed_ids=removed)
                            prior=retained.get(end)
                            retained[end]=details
                            if prior!=details:
                                event='site_source_cycle_corrected' if prior else 'site_source_cycle'
                                w.emit(event,**summary,roster_observed_full_window=complete,
                                       members_changed=len(entered),members_removed=len(removed))
                            last_cycle_end=max(last_cycle_end,end)
                            schedule.changed_cycles.discard(end)
                        except Exception as error:
                            w.emit('site_source_cycle_unavailable',error_type=type(error).__name__)
                            break
                    control.site_cycles=[retained[end] for end in sorted(retained)]
                    metrics={**schedule.metrics(time.time()),**w.measurement(),**utilization.sample(),
                        'pending_delivery_packages':schedule.execute('SELECT COUNT(*) AS n FROM runtime_pending').fetchone()['n'],
                        'pending_delivery_package_age_seconds':package_age,
                        'comments_synchronization_status':comments.status,
                        'at':w.datetime.now(w.timezone.utc).isoformat(),
                        'worker_started_at':w.STARTED_AT,'deployment_sha':w.release_sha(),
                        'runtime_sha256':runtime_digest,
                        'last_successful_delivery':pending.last_delivery,
                        'archive_write_failures_this_session':pending.write_failures,
                        'delivery_active':loop.kind=='delivery','collector_processes':len(loop.jobs),
                        'queue_capacity_bytes':48*1024**2,'delivery_batch_target_bytes':limits.delivery_bytes,
                        'pg_space':{k:shared.get('pg',{}).get(k) for k in
                                    ('used_bytes','capacity_bytes','utilization','level','admit_collectors')},
                        'catchup_active':catchup_active(),
                        'memory_level':mem_level,
                        'children_rss_bytes':mem.get('children_rss_bytes') or {},
                        'windows':windows,'provider_restarts':None,
                        'window_complete':{label:bool(windows.get(label,{}).get('complete_window'))
                                           for label in ('5m','30m','1h','24h')}}
                    shared['runtime']=metrics
                    w.emit('continuous_status',**metrics)
                    if int(now//300)!=shared.get('holds_period'):
                        shared['holds_period']=int(now//300)
                        try:w.emit('social_schedule_holds',platforms=schedule.social_holds(time.time()))
                        except Exception as error:w.emit('social_schedule_unavailable',error_type=error_type(error))
                    next_metrics=now+30
            time.sleep(.1 if loop.jobs or loop.future is not None else 1)
        w.emit('worker_shutdown',pending_preserved=True)
    finally:
        resources=[('pipeline',loop),('comments',comments),('index',feed),
                   # The private adapter owns an independent Drive OAuth transport.
                   ('warm_drive_client',getattr(warm_cache,'_service',None)),
                   ('drive_client',getattr(store,'service',None)),('writer_session',journal)]
        for name,resource in resources:
            if resource is None:continue
            close=getattr(resource,'close',None)
            if close is not None:
                try:close()
                except Exception as error:w.emit('resource_cleanup_failed',component=name,error_type=error_type(error))
