"""Existing journal protocol with a disposable disk index instead of a RAM archive.

One delivery lane owns this instance and its Drive client. SQL pending/leases
remain exclusively owned by the supervisor, never by the delivery thread.
"""
import copy
import json
import os
import tempfile
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from drive_store import EncodedSizeLimit
from archive_index import ArchiveIndex,Rows,configured_capacity,temporary_capacity,verify_scratch
import warm_index
import platform_feed
from feed_journal import FeedJournal,HEAD,CHECKPOINT,MAX_REPLAY_PAGES,read_page,sequence
from publish import load_base_snapshot,publish,confirm_collection,now
from storage import validate_package
from verified_replay import VerifiedReplay, RevisionWindow
from recent_feed import NAME as RECENT_FEED, MAX_BYTES as MAX_RECENT_BYTES, candidate as recent_candidate, feed_digest
from recent_feed import HOT_NAME as HOT_FEED, HOT_MAX_BYTES, hot_candidate

# Cold replay keeps at most 256 MiB in scratch and refetches older immutable
# pages by verified reference. The same bound governs extending a large base.
MAX_BOOTSTRAP_PAGES=32768


class IndexedFeedJournal(FeedJournal):
    def __init__(self,store,*,observe=lambda phase,**fields:None,restore_cursors=True,warm_read=False,warm_cache=None):
        self.store=store
        max_bytes, guarded_capacity = configured_capacity()
        scratch=os.getenv('SQLITE_TMPDIR') or None
        try:
            self.directory=tempfile.TemporaryDirectory(prefix='argus-read-model-',dir=scratch)
        except OSError:
            if scratch is None:raise
            if guarded_capacity:raise ValueError('archive_index_scratch_unverified') from None
            self.directory=tempfile.TemporaryDirectory(prefix='argus-read-model-')
            observe('index_scratch_fallback')
        self.index=None
        self._compact_retry_at=0
        self._analytics=None
        self._analytics_build=None
        self._analytics_view=None
        self._analytics_sources=None
        self._analytics_dimensions=None
        self._recent_verified=None
        self._hot_verified=None
        self._hot_checked_bucket=None
        self._platform_order=None
        self._platform_slot=0
        self._platform_verified={}
        self._platform_failed_until=0
        self._warm_read=warm_read
        self._warm_cache=warm_cache
        self._warm_verified_base=None
        last_storage={}
        try:
            path=Path(self.directory.name)/'archive.sqlite'
            observe('index_bootstrap_before')
            if guarded_capacity:verify_scratch(self.directory.name,max_bytes,observe)
            self.base=store.read_json('catalog.json')
            self.head=store.read_json(HEAD)
            rows_put=0
            # Only narrow tuples, not a second copy of canonical article data.
            platform_bootstrap=[]
            def flush_platform_bootstrap():
                if self._platform_order is not None and platform_bootstrap:
                    try:self._platform_order.apply_ranks(platform_bootstrap)
                    except Exception:self._platform_reset()
                platform_bootstrap.clear()
            last_beat=time.monotonic()
            def consume(row,*,initial=False,overwritten=False):
                nonlocal rows_put,last_beat,last_storage
                if overwritten:
                    # The newer row has already passed the independent page
                    # hash, chain and ID checks. Reapply all old identities in
                    # chronological order, without recompressing a stale body.
                    self.index.put_aliases(self.index.db,row)
                else:
                    self.index.put(row,initial=initial)
                if not overwritten and self._platform_order is not None:
                    try:
                        platform_bootstrap.append(self._platform_order.rank(row))
                        if len(platform_bootstrap)>=1024:flush_platform_bootstrap()
                    except Exception:
                        platform_bootstrap.clear()
                        self._platform_reset()
                rows_put+=1
                now=time.monotonic()
                # Heartbeat every 2500 rows or 15s so Hostless logs show progress.
                if rows_put%2500==0 or now-last_beat>=15:
                    last_storage=self.index.storage_stats()
                    observe('index_bootstrap_progress',rows=rows_put,pages=0,**last_storage)
                    last_beat=now
            restored=self._restore_warm(path,observe) if warm_read else None
            if restored is not None:
                # A cache only counts its own suffix. One row per page is a
                # safe upper bound. Fall back to an exact count for long tails.
                upper=sequence(self.head)-sequence(restored.base_checkpoint)
                if upper>MAX_BOOTSTRAP_PAGES-MAX_REPLAY_PAGES:
                    path.unlink()
                    restored=None
            if restored is not None:
                self.index=ArchiveIndex(str(path),max_bytes=max_bytes,
                    max_temp_bytes=temporary_capacity(max_bytes) if guarded_capacity else None,restored=True,track_sources=True)
                meta=restored.meta;checkpoint=restored.base_checkpoint
                boot_pages=restored.replayed_pages;rows_put=self.index.count()
                observe('index_bootstrap_warm_hit',rows=rows_put,pages=boot_pages)
            else:
                self.index=ArchiveIndex(str(path),max_bytes=max_bytes,
                    max_temp_bytes=temporary_capacity(max_bytes) if guarded_capacity else None,track_sources=True)
                if os.getenv('ARGUS_PLATFORM_FEEDS_ENABLED')=='1':self._platform_open()
                with self.index.db:
                    meta=load_base_snapshot(store,self.base,item_consumer=lambda row:consume(row,initial=True))
                    checkpoint=meta.get(CHECKPOINT)
                    floor=sequence(checkpoint);cursor=self.head
                    # Walk the chain backwards, but apply every page in chronological
                    # order. Keep one bounded scratch window; if it fills, retain
                    # only the immutable references for older pages and re-verify
                    # those on readback. Small archives still fetch each page once.
                    boot_pages=0
                    older=[]
                    revisions=RevisionWindow()
                    known_packages=set(meta['packages'])
                    deltas=meta.setdefault('collection_deltas',{})
                    seen_deltas=set(deltas)
                    meta['collection_deltas']=deltas=dict(list(deltas.items())[-8:])
                    def apply_page(page):
                        for row,stale in revisions.next_page(page['items']):
                            consume(row,overwritten=stale)
                        package=page.get('package_id')
                        if package and package not in known_packages:
                            known_packages.add(package)
                            meta['packages'].append(package)
                        # Preserve the last eight distinct receipts in original
                        # insertion order without pinning all historical keys.
                        if package and (package in deltas or package not in seen_deltas):
                            seen_deltas.add(package)
                            deltas[package]=page.get('new_keys',[])
                            if len(deltas)>8:del deltas[next(iter(deltas))]
                        meta['updated_at']=page.get('updated_at',meta.get('updated_at'))
                    directory=getattr(store,'prefetch_live_pages',nullcontext) if sequence(cursor)-floor>256 else nullcontext
                    with directory() as prefetched, VerifiedReplay(MAX_BOOTSTRAP_PAGES) as pages:
                        while sequence(cursor)>floor:
                            if boot_pages>=MAX_BOOTSTRAP_PAGES:raise ValueError('feed_compaction_required')
                            page,wire=read_page(store,cursor,include_wire=True)
                            if cursor['first']<=floor:raise ValueError('feed_checkpoint_inside_page')
                            revisions.record(page['items'])
                            if not older:
                                try:
                                    pages.append_verified(page,wire,revisions.masks[-1])
                                except ValueError as error:
                                    if str(error)!='verified_replay_capacity_exceeded' or not len(pages):
                                        raise
                                    older.append({key:cursor[key] for key in ('id','sha','first','last')})
                            else:
                                older.append({key:cursor[key] for key in ('id','sha','first','last')})
                            del wire
                            cursor=page.get('previous')
                            boot_pages+=1
                            observe('index_bootstrap_progress',rows=rows_put,pages=boot_pages)
                            del page
                        if cursor!=meta.get(CHECKPOINT):raise ValueError('feed_checkpoint_mismatch')
                        revisions.seen.clear()
                        observe('index_bootstrap_replay',pages=boot_pages,cached_pages=len(pages),
                                refetch_pages=len(older),scratch_bytes=pages.size,
                                overwritten_rows=revisions.overwritten,prefetched_pages=prefetched or 0)
                        for reference in reversed(older):
                            apply_page(read_page(store,reference))
                        for page in pages:
                            apply_page(page)
                            del page
            # A warm cache may already contain a descendant of the canonical
            # compacted base. Diagnostics count from the verified base, not the
            # cache manifest head or from this worker's startup head.
            self.compaction_base_sequence=sequence(checkpoint)
            self._inherited_pages=boot_pages if restored is None else upper
            meta['collection_deltas']=dict(list(meta.get('collection_deltas',{}).items())[-8:])
            self.snapshot={**meta,'items':Rows(self.index),CHECKPOINT:self.head}
            self.index_head=self.head;self.index_snapshot=dict(self.snapshot)
            self.verify_head()
            # Cold replay already handled every canonical row; never decode
            # those rows again for the optional projection. Do not mark the
            # sidecar in sync until archive HEAD has actually been verified.
            flush_platform_bootstrap()
            if restored is None and self._platform_order is not None:
                self._platform_order.ready=True
            if warm_read and self.base:
                self._warm_verified_base=(warm_index.catalog_digest(self.base),checkpoint)
            # Historical live pages are already durable on Drive. Counting them
            # toward compaction forced a full catalog rewrite before collectors
            # could deliver and exhausted the single Free-tier archive writer.
            self.compacted=time.monotonic();self.pages=0;self.bytes=0
            self.last_write_seconds=None;self.verified_state=None;self.monitor=None;self.catalog=None
            self.cursor=None
            if restore_cursors:self.restore_cursors()
            # Analytics is deferred until first maintenance publish — startup only
            # needs the dedup identity index for safe fresh collection.
            self._analytics_sources=(store.read_json('sources.json') or {}).get('sources',[])
            self._analytics_ready=False
            self.changed=[];self.reconciled=False
            observe('index_bootstrap_after',rows=rows_put,pages=boot_pages)
        except BaseException:
            if last_storage:
                # SQLITE_FULL may roll back the entire bootstrap transaction.
                # Preserve the last successful allocation sample, not a false
                # post-rollback zero, without retrying any skipped row.
                try:observe('index_storage_last_progress',**last_storage)
                except Exception:pass
            self.close();raise

    def _warm_binding(self,base,head,schema):
        return {'folder':self.store.root,'catalog_sha':warm_index.catalog_digest(base),
                'head':head,'schema_sha':schema}

    @staticmethod
    def _apply_warm_page(db,meta,page):
        for item in page['items']:ArchiveIndex.put_on(db,item)
        package=page.get('package_id')
        if package and package not in meta['packages']:meta['packages'].append(package)
        if package:meta.setdefault('collection_deltas',{})[package]=page.get('new_keys',[])
        meta['updated_at']=page.get('updated_at',meta.get('updated_at'))

    def _warm_cache_store(self):
        cache=self._warm_cache
        if cache is None:return None
        if cache.root==self.store.root or cache.archive_root!=self.store.root:
            raise ValueError('warm_cache_folder_mismatch')
        return cache

    def _restore_warm(self,path,observe):
        if not self.base:return None
        try:
            cache=self._warm_cache_store()
            if cache is None:return None
            schema_index=ArchiveIndex(':memory:')
            try:schema=warm_index.sqlite_schema_digest(schema_index.db)
            finally:schema_index.close()
            binding=self._warm_binding(self.base,self.head,schema)
            current=lambda:self._warm_binding(self.store.read_json('catalog.json'),self.store.read_json(HEAD),schema)
            return warm_index.restore_descendant(cache,path,binding,current,archive=self.store,
                                                 apply_page=self._apply_warm_page,enabled=True)
        except Exception as error:
            # Cache is strictly optional; full canonical replay remains unchanged.
            observe('index_bootstrap_warm_fallback',code=type(error).__name__)
            return None

    def seed_warm_index(self,*,enabled=False):
        """Proposed manual fenced maintenance step; never called by startup/delivery."""
        if not enabled or not self._warm_verified_base or self.index_head!=self.head:
            return False
        cache=self._warm_cache_store()
        if cache is None:return False
        catalog_sha,checkpoint=self._warm_verified_base
        schema=warm_index.sqlite_schema_digest(self.index.db)
        binding=self._warm_binding(self.base,self.head,schema)
        if catalog_sha!=binding['catalog_sha']:return False
        self.verify_head()
        current=lambda:self._warm_binding(self.store.read_json('catalog.json'),self.store.read_json(HEAD),schema)
        meta={k:v for k,v in self.snapshot.items() if k!='items'}
        return warm_index.publish(cache,self.index.db,meta,binding,current,
                                  verified_catalog=self.base,base_checkpoint=checkpoint,enabled=True)

    def _update_analytics(self,changed):
        # A cold index is built from the verified rows during maintenance.
        # A warm index already contains every earlier contribution. Rebuilding
        # it on each write would scan all posts while the only writer is held.
        if self._analytics is not None:
            self._analytics.update(changed)
        elif self._analytics_build is not None:
            # A new item may sort before the last scanned ID. Incorporate
            # acknowledged changes even while the first projection is partial.
            self._analytics_build[0].update(changed)

    def _advance_analytics(self,seconds=20):
        """Yield the sole writer between bounded scans of a cold archive."""
        if self._analytics is not None or (not self._analytics_build and self.index.count()<10000):
            return True
        from analytics_snapshot import AnalyticsIndex
        sources=(self.catalog or {}).get('sources') or self._analytics_sources or []
        dimensions={(s['platform'],s['id']):(s.get('category'),s.get('region'),s.get('name'))
                    for s in sources}
        if self._analytics_build is None or self._analytics_build[2]!=dimensions:
            self._analytics_build=None
            self._analytics_build=(AnalyticsIndex((),sources),None,dimensions)
        building,cursor,_=self._analytics_build
        deadline=time.monotonic()+seconds
        def scan(start):
            nonlocal cursor
            for key,row in self.index.after(start,128):
                yield row
                cursor=key
        while True:
            start=cursor
            building.update(scan(start))
            if cursor==start:
                self._analytics=building
                self._analytics_dimensions=dimensions
                self._analytics_build=None
                return True
            self._analytics_build=(building,cursor,dimensions)
            if time.monotonic()>=deadline:return False

    @property
    def analytics(self):
        from analytics_snapshot import AnalyticsIndex
        sources=self.catalog.get('sources') if isinstance(self.catalog,dict) else None
        sources=sources or self._analytics_sources or []
        # These are the only source defaults consumed by contribution().
        # Ignore polling, control, and other unrelated registry changes.
        dimensions={(s['platform'],s['id']):(s.get('category'),s.get('region'),s.get('name'))
                    for s in sources}
        if self._analytics is None or dimensions!=self._analytics_dimensions:
            self._analytics_build=None
            self._analytics=None
            self._analytics=AnalyticsIndex(self.index.rows(),sources)
            self._analytics_dimensions=dimensions
        return self._analytics

    @analytics.setter
    def analytics(self,value):
        self._analytics_build=None
        self._analytics=value

    def restore_cursors(self):
        from cursor_journal import CursorJournal
        self.cursor=CursorJournal(self.store);self.verified_state=self.cursor.state
        # Historical cursor pages are durable; compact only growth from this process.
        self.cursor.pages=0;self.cursor.bytes=0;self.cursor.compacted=time.monotonic()

    def commit(self,snapshot,previous,base,*,push_receipt=None,assessment=None,reobservation=None):
        # Existing upload, page integrity, fencing and final HEAD readback protocol.
        FeedJournal.commit(self,snapshot,previous,base,push_receipt=push_receipt,assessment=assessment,
                           reobservation=reobservation)
        with self.index.db:
            for item in snapshot['items']:self.index.put(item)
        self.changed=snapshot['items']
        self.snapshot={**self.snapshot,'items':Rows(self.index)}
        self.index_head=self.head;self.index_snapshot=dict(self.snapshot)
        self._platform_apply(snapshot['items'])
        if self._analytics_view is not None:
            try:self._analytics_view.changed(snapshot['items'])
            except Exception:self._analytics_view=None

    def deliver(self,package,report):
        if getattr(self,'invalid',False):
            self.reconcile()
        try:return self._deliver(package,report)
        except BaseException:
            # A lost HEAD acknowledgement is ambiguous: rebuild from Drive
            # before retry, never advance SQL or guess that the upload failed.
            self.invalid=True;raise

    def reconcile(self):
        # Failed upload/readback does not imply the remote write failed. Reconcile
        # only the verified tail since our last committed local index checkpoint.
        if self.store.read_json('catalog.json')!=self.base:
            # A genuinely different compacted base requires full verification.
            store=self.store;catalog=self.catalog;self.close();self.__init__(store,warm_read=self._warm_read,warm_cache=self._warm_cache);self.catalog=catalog
            self.invalid=False;self.reconciled=True;return
        head=self.store.read_json(HEAD);cursor=head;meta=dict(self.index_snapshot)
        with VerifiedReplay(MAX_REPLAY_PAGES) as pages:
            while sequence(cursor)>sequence(self.index_head):
                page=read_page(self.store,cursor);pages.append(page);cursor=page.get('previous')
            if cursor!=self.index_head:raise ValueError('feed_recovery_checkpoint_mismatch')
            with self.index.db:
                for page in pages:
                    for row in page['items']:self.index.put(row)
                    package=page.get('package_id')
                    if package and package not in meta['packages']:meta['packages']=[*meta['packages'],package]
                    if package:meta['collection_deltas']={**meta.get('collection_deltas',{}),package:page.get('new_keys',[])}
                    meta['updated_at']=page.get('updated_at',meta.get('updated_at'))
                if self.store.read_json(HEAD)!=head or self.store.read_json('catalog.json')!=self.base:
                    raise ValueError('feed_changed_during_recovery')
            self.pages+=len(pages);self.bytes+=pages.size
            # Only replay projections for pages already checksum verified and
            # committed to the canonical index. The sidecar cannot affect ACK.
            if self._platform_order is not None:
                self._platform_apply(row for page in pages for row in page['items'])
            # The base and the tail have been verified. Keep completed work
            # across an ambiguous acknowledgement, including a partial scan.
            if self._analytics_view is not None:
                try:self._analytics_view.changed(row for page in pages for row in page['items'])
                except Exception:self._analytics_view=None
        meta['collection_deltas']=dict(list(meta.get('collection_deltas',{}).items())[-8:])
        self.head=head;self.index_head=head
        self.snapshot={**meta,'items':Rows(self.index),CHECKPOINT:head}
        self.index_snapshot=dict(self.snapshot)
        from cursor_journal import CursorJournal
        self.cursor=CursorJournal(self.store);self.verified_state=self.cursor.state
        self._analytics=None
        self._analytics_build=None
        self._analytics_sources=(self.catalog or self.store.read_json('sources.json') or {}).get('sources',[])
        self.changed=[];self.verify_head();self.invalid=False;self.reconciled=True

    def _page_limit(self):
        # Never expose a HEAD that the indexed cold reader cannot replay.
        # The extra room is available only after the encoder hit its own cap
        # before uploading anything. Generic writers keep their original cap.
        available=MAX_BOOTSTRAP_PAGES-self._inherited_pages
        return available if self._compact_retry_at else min(MAX_REPLAY_PAGES,available)

    def compact(self,force=False):
        if not super().compact(force=force):return False
        # Only a new, independently read-back catalog retires inherited pages.
        self._inherited_pages=0
        self._compact_retry_at=0
        self.compaction_base_sequence=sequence(self.head)
        return True

    def _deliver(self,package,report):
        from collection_state import commit
        if (self.pages>=min(MAX_REPLAY_PAGES,MAX_BOOTSTRAP_PAGES-self._inherited_pages)-4
                and time.monotonic()>=self._compact_retry_at):
            try:self.compact(force=True)
            except EncodedSizeLimit:
                # The catalog and all existing pages remain authoritative.
                # Never turn an upload, readback or writer conflict into ACK.
                self._compact_retry_at=time.monotonic()+3600
        self.verify_head();self.changed=[]
        report.setdefault('archive_attempt_at',now())
        push_receipt=None
        assessment=None
        reobservation=None
        # Normalization/dedup touches only identities in this bounded package.
        with tempfile.TemporaryDirectory() as temp,validate_package(package,temp) as (manifest,posts,_):
            previous={**self.snapshot,'items':self.index.touched(posts)}
            package_id=manifest['package_id']
            if os.getenv('ARGUS_PUSH_ARCHIVE_PROVENANCE')=='1':
                from push_provenance import provenance
                push_receipt=provenance(report,posts,sample=manifest['sample'])
            if not manifest['sample'] and os.getenv('ARGUS_TYPESAFE_ARCHIVE_EVIDENCE')=='1':
                from assessment_evidence import candidates
                from social_assessment_writer import social_candidates
                authored,telegram=candidates(report)
                assessment=(authored,telegram,social_candidates(report,posts))
                from assessment_reobservation import candidates as reobservation_candidates
                reobservation=reobservation_candidates(report,posts)
                # This disposable cache suppresses unchanged proof-only writes,
                # never capture checks. Content/metric changes still follow the
                # normal publication path. A restart can only repeat evidence.
                from assessment_evidence import digest
                from publish_hourly import changes
                changed_keys={post['canonical_key'] for post in changes(posts,previous)[0]}
                remembered=getattr(self,'_reobserved',{})
                old_rows={row['id']:row for row in previous['items']}
                authored, evidence=reobservation
                selected={}
                for key, observation in evidence.items():
                    old=old_rows.get(key)
                    prior=remembered.get(key)
                    signature=digest(observation[:-1])
                    if (key in changed_keys or prior is None or prior[:2]!=(signature,digest(old))
                            or not 0<=authored-prior[2]<1800 or sequence(self.head)-prior[3]>=8000):
                        selected[key]=observation
                reobservation=authored,selected
        result=publish(self.store,package,measure=True,changes_only=True,
                       site_sources=(self.catalog or {}).get('sources',()),
                       previous_snapshot=previous,
                       commit_callback=lambda snapshot,previous,base:self.commit(snapshot,previous,base,push_receipt=push_receipt,assessment=assessment,reobservation=reobservation),
                       import_time=report['archive_attempt_at'],
                       force_observations=tuple(reobservation[1]) if reobservation else ())
        self.verify_head()
        if reobservation and reobservation[1]:
            from assessment_reobservation import bind as bind_observation
            from assessment_evidence import digest
            remembered=getattr(self,'_reobserved',{})
            for row in self.changed:
                key=row['id'];observation=reobservation[1].get(key)
                if observation is not None and bind_observation(row,observation) is not None:
                    remembered.pop(key,None)
                    remembered[key]=(digest(observation[:-1]),digest(row),reobservation[0],sequence(self.head))
            while len(remembered)>16000:
                remembered.pop(next(iter(remembered)))
            self._reobserved=remembered
        with tempfile.TemporaryDirectory() as temp,validate_package(package,temp) as (_,posts,_):
            touched={**self.snapshot,'items':self.index.touched(posts)}
        confirm_collection(touched,result,report)
        if not report.get('permalink_backfill'):
            self.verified_state=commit(self.store,report,snapshot=self.snapshot,return_state=True,
                                       identities=self.index,news_items=self.index.news(),
                                       previous_state=self.cursor.state,persist=self.cursor.commit,commit_key=package_id)
        self._analytics_ready=True
        return {'state':copy.deepcopy(self.verified_state),'changed':self.changed,
                'archive_posts':self.index.count(),'feed_sequence':sequence(self.head)}

    def publish_recent_feed(self):
        """Run on the fenced maintenance lane, never in delivery acknowledgement."""
        value,raw=recent_candidate(self.index,self.index_head,datetime.now(timezone.utc))
        stamp=(value['head'],feed_digest(value))
        if stamp==self._recent_verified:
            return False
        self.verify_head()
        old=self.store.read_bytes(RECENT_FEED,MAX_RECENT_BYTES)
        if old is not None:
            try:
                existing=json.loads(old)
                if (isinstance(existing,dict) and existing.get('schema')==1
                        and isinstance(existing.get('generated_at'),str)
                        and all(existing.get(key)==value.get(key) for key in ('head','payload','sha256','undated','unclassified'))):
                    self._recent_verified=stamp
                    return False
            except (ValueError,TypeError):
                pass
        self.store.put(RECENT_FEED,raw,mutable=True)
        if self.store.read_bytes(RECENT_FEED,MAX_RECENT_BYTES)!=raw:
            raise ValueError('recent_feed_readback')
        self._recent_verified=stamp
        return True

    def publish_hot_feed(self):
        """Run on the fenced maintenance lane, never in delivery acknowledgement."""
        instant=datetime.now(timezone.utc)
        bucket=int(instant.timestamp())//60
        if (self._hot_verified is not None and self._hot_verified[0]==self.index_head
                and self._hot_checked_bucket==bucket):
            return False
        value,raw=hot_candidate(self.index,self.index_head,instant)
        stamp=(value['head'],feed_digest(value))
        if stamp==self._hot_verified:
            self._hot_checked_bucket=bucket
            return False
        self.verify_head()
        old=self.store.read_bytes(HOT_FEED,HOT_MAX_BYTES) if self._hot_verified is None else None
        if old is not None:
            try:
                existing=json.loads(old)
                if (isinstance(existing,dict) and existing.get('schema')==1
                        and isinstance(existing.get('generated_at'),str)
                        and all(existing.get(key)==value.get(key) for key in ('head','payload','sha256','undated','unclassified'))):
                    self._hot_verified=stamp
                    self._hot_checked_bucket=bucket
                    return False
            except (ValueError,TypeError):
                pass
        self.store.put(HOT_FEED,raw,mutable=True)
        if self.store.read_bytes(HOT_FEED,HOT_MAX_BYTES)!=raw:
            raise ValueError('hot_feed_readback')
        self._hot_verified=stamp
        self._hot_checked_bucket=bucket
        return True

    def _platform_reset(self):
        order=self._platform_order
        self._platform_order=None
        self._platform_failed_until=time.monotonic()+300
        # A broken optional sidecar must never govern archive ACK/recovery.
        try:
            if order is not None:order.close()
        except Exception:
            pass

    def _platform_apply(self, rows):
        if self._platform_order is None:
            return
        try:self._platform_order.apply(rows)
        except Exception:self._platform_reset()

    def _platform_open(self):
        path=Path(self.directory.name)/'platform.sqlite'
        try:
            path.unlink(missing_ok=True)
            self._platform_order=platform_feed.PlatformFeedOrder(path)
        except Exception:
            self._platform_reset()

    def publish_platform_feeds(self):
        if time.monotonic()<self._platform_failed_until:
            return 'platform_feed_unavailable'
        if self._platform_order is None:self._platform_open()
        order=self._platform_order
        if order is None:return 'platform_feed_unavailable'
        try:
            if not order.advance(self.index):
                return 'platform_feed_backfill'
        except Exception:
            self._platform_reset()
            return 'platform_feed_unavailable'

        instant=datetime.now(timezone.utc)
        failure=None
        # At most two candidates/uploads/readbacks per shared writer turn.
        # Rotate past any failing platform so other slices remain independent.
        for _ in range(platform_feed.PUBLISH_PER_CYCLE):
            platform=platform_feed.PLATFORMS[self._platform_slot]
            self._platform_slot=(self._platform_slot+1)%len(platform_feed.PLATFORMS)
            try:
                value,raw=platform_feed.candidate(order,self.index,platform,self.index_head,instant)
            except ValueError as exc:
                if str(exc)=='platform_feed_projection_mismatch':
                    self._platform_reset()
                    return 'platform_feed_unavailable'
                failure='platform_feed_unavailable'
                continue
            stamp=self._platform_verified.get(platform)
            if stamp and stamp[0]==feed_digest(value) and instant<stamp[1]+platform_feed.RENEW_AFTER:
                continue
            try:
                self.verify_head()
                filename=platform_feed.name(platform)
                if stamp is None:
                    old=self.store.read_bytes(filename,platform_feed.MAX_BYTES)
                    if old is not None:
                        try:
                            prior=json.loads(old)
                            published=datetime.fromisoformat(prior['generated_at'].replace('Z','+00:00'))
                            if (prior.get('schema')==1 and published.utcoffset() is not None
                                    and published<=instant<published+platform_feed.RENEW_AFTER
                                    and all(prior.get(k)==value.get(k) for k in ('head','payload','sha256','undated','unclassified'))):
                                self._platform_verified[platform]=(feed_digest(value),published)
                                continue
                        except (TypeError,ValueError,AttributeError,KeyError):
                            pass
                self.store.put(filename,raw,mutable=True)
                if self.store.read_bytes(filename,platform_feed.MAX_BYTES)!=raw:
                    raise ValueError('platform_feed_readback')
                self._platform_verified[platform]=(feed_digest(value),instant)
            except Exception:
                failure='platform_feed_unavailable'
        return failure

    def maintenance(self,report,*,runtime=None):
        # Throttled separately from microbatch delivery; streams rows from disk.
        # Compact/analytics must never block the sole archive writer: historical
        # rebuilds and oversized analytics snapshots are skipped until growth
        # from this process makes them necessary and safe.
        from publish_incremental import write_monitor
        skipped=[]
        try:
            self.publish_recent_feed()
        except Exception:
            # This optional read model must never govern archival acknowledgement.
            # A later maintenance cycle retries from the same verified index.
            skipped.append('recent_feed_unavailable')
        if os.getenv('ARGUS_HOT_FEED_ENABLED')=='1':
            try:self.publish_hot_feed()
            except Exception:
                skipped.append('hot_feed_unavailable')
        if os.getenv('ARGUS_PLATFORM_FEEDS_ENABLED')=='1':
            try:
                outcome=self.publish_platform_feeds()
                if outcome:skipped.append(outcome)
            except Exception:
                skipped.append('platform_feed_unavailable')

        for name,action in (('feed_compact',self.compact),('cursor_compact',self.cursor.compact)):
            if name=='feed_compact' and time.monotonic()<self._compact_retry_at:
                skipped.append('feed_compaction_size_limit')
                continue
            try:action()
            except EncodedSizeLimit:
                if name!='feed_compact':raise
                # Encoding stopped before any upload. Keep the verified base,
                # journal and replay counters. Retry this optional snapshot at
                # most hourly so cursor, monitor and source sync can proceed.
                # The indexed writer still enforces the cold replay bound.
                self._compact_retry_at=time.monotonic()+3600
                skipped.append('feed_compaction_size_limit')
            except ValueError as error:
                code=str(error) or type(error).__name__
                if code in {'compaction_readback','feed_compaction_required','cursor_compaction_readback'}:
                    skipped.append(code);continue
                raise
        if self._analytics_ready and not self._advance_analytics():
            skipped.append('analytics_backfill')
        elif self._analytics_ready:
            try:self.publish_analytics()
            except ValueError as error:
                code=str(error) or type(error).__name__
                if code in {'analytics_snapshot_too_large','analytics_readback_failed',
                            'analytics_pointer_readback_failed'}:
                    skipped.append(code)
                else:raise
        else:
            skipped.append('analytics_deferred_until_delivery')
        # Only the private, verified SQLite index feeds the optional view.
        # No model inference on delivery and no dependency on browser sessions.
        extra={}
        if self._analytics_ready and os.getenv('ARGUS_ANALYTICS_VIEW','1')=='1':
            outcome='analytics_view_unavailable'
            try:
                if not getattr(self,'invalid',False) and self.index_head==self.head:
                    from analytics_view import AnalyticsView
                    if self._analytics_view is None:self._analytics_view=AnalyticsView()
                    outcome=self._analytics_view.publish(self.store,self.index,self.base,self.head,
                                                         self.snapshot.get('updated_at'))
            except Exception:
                self._analytics_view=None
            extra['analytics_view']=outcome
            if outcome in ('analytics_view_unavailable','analytics_view_size_limit','analytics_view_conflict'):
                skipped.append(outcome)
        if skipped:extra['maintenance_skipped']=skipped
        if runtime is not None:extra['runtime']=runtime
        self.monitor=write_monitor(self.store,report,self.snapshot,verified_state=self.verified_state,
                                   catalog=self.catalog,items_factory=self.index.source_index.monitor_items,extra=extra)
        return self.monitor

    def close(self):
        if self._platform_order is not None:self._platform_reset()
        if self.index is not None:self.index.close()
        self.directory.cleanup()
