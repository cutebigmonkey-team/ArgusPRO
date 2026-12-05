"""Disposable PostgreSQL + real collection/publication integration, offline only."""
import hashlib,json,os,platform,subprocess,sys,time
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
for folder in ('hostless','drive','collect','local-storage'):
    sys.path.insert(0,'/app/ops/'+folder)
import worker
from argus_collectors.postgres import PostgresJournal
from schedule_store import ScheduleStore
from comments_store import Comments
from feed_journal import FeedJournal,HEAD
from publish import publish,load_snapshot
from storage import pack
from drive_store import encoded
from registry import default_registry
import source_origin
# Fixture registry is authoritative: do not auto-add shipped real-world sources.
source_origin.is_catalog_addition=lambda source: False
from memory import measurement,release
ROOT=Path('/tmp/argus-full-cycle');ROOT.mkdir(exist_ok=True)
DSN='postgresql://postgres@127.0.0.1:5432/argus_comments_test'
SCHEMA='argus_disposable_full_cycle'
SEED_POSTS=int(os.getenv('ARGUS_TEST_SEED_POSTS','50924'))
assert 1 <= SEED_POSTS <= 50924
TEXT_REPEATS=int(os.getenv('ARGUS_TEST_TEXT_REPEATS','1'))
assert 1 <= TEXT_REPEATS <= 10
ARTICLE_REPEATS=int(os.getenv('ARGUS_TEST_ARTICLE_REPEATS','400'))
assert 1 <= ARTICLE_REPEATS <= 1100

class DiskStore:
    """DriveStore interface with durable local bytes and immutable-name checks."""
    def __init__(self):
        self.path=ROOT/'drive-test-store';self.path.mkdir(exist_ok=True);self.root='disposable-test-store'
        self.telemetry={};self.lose_head=False
    def assert_private(self):return None
    def read_bytes(self,name,limit):
        assert '/' not in name
        path=self.path/name
        if not path.exists():return None
        with path.open('rb') as stream:
            data=stream.read(limit+1)
            # Model remote Drive bytes, not an ever-growing local archive cache.
            os.posix_fadvise(stream.fileno(),0,0,os.POSIX_FADV_DONTNEED)
        if len(data)>limit:raise ValueError('Archive JSON is too large')
        return data
    def read_json(self,name):
        raw=self.read_bytes(name,256*1024**2)
        return json.loads(raw) if raw is not None else None
    def put(self,name,data,mutable=False):
        assert '/' not in name
        path=self.path/name
        if path.exists() and not mutable and self.read_bytes(name,len(data))!=data:raise ValueError('Immutable')
        temp=path.with_suffix(path.suffix+'.tmp')
        with temp.open('wb') as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
            os.posix_fadvise(stream.fileno(),0,0,os.POSIX_FADV_DONTNEED)
        temp.replace(path)
        return 'file_'+hashlib.sha256(name.encode()).hexdigest()
    def json(self,name,value,mutable=False):
        answer=self.put(name,encoded(value),mutable)
        if self.lose_head and name==HEAD:
            self.lose_head=False;raise OSError('injected lost head acknowledgement')
        return answer

def record(event,**kw):
    row={'event':event,'at':datetime.now(timezone.utc).isoformat(),**kw}
    print(json.dumps(row),flush=True)
    with (ROOT/'evidence.jsonl').open('a') as f:f.write(json.dumps(row)+'\n')

def connect():
    journal=PostgresJournal(DSN,schema=SCHEMA,verify_tls=False)
    assert journal.db.connection.execute('SELECT current_database() AS n').fetchone()['n']=='argus_comments_test'
    return journal,ScheduleStore(journal.db.connection)

def count(db,table):return db.execute('SELECT COUNT(*) AS n FROM '+table).fetchone()['n']

def seed():
    store=DiskStore();media=ROOT/'media';media.mkdir(exist_ok=True)
    sources=[dict(id='fixture-'+str(i),name='Synthetic source '+str(i),url='https://'+('a' if i==0 else 'b' if i==1 else 'source'+str(i))+'.fixture.invalid/feed',platform='rss',origin='general',enabled=i<2,references=[{'kind':'discovered_public_feed'}]) for i in range(1317)]
    store.json('sources.json',{'sources':sources})
    posts=ROOT/'seed.jsonl'
    with posts.open('w') as f:
        for i in range(SEED_POSTS):
            sid='fixture-'+str(i%1317);url='https://archive.fixture.invalid/post/'+str(i)
            post={'canonical_key':'rss:'+hashlib.sha256(url.encode()).hexdigest(),'platform':'rss','post_url':url,'text':(str(i)+' Synthetic article Публікація 🔥 ')*TEXT_REPEATS,'published_at':'2026-11-08T13:00:00Z','observed_at':'2026-11-08T13:00:01Z','source_id':sid,'source_url':sources[i%1317]['url'],'origin':'general','media':[]}
            f.write(json.dumps(post,ensure_ascii=False)+'\n')
    with posts.open('rb') as stream:
        os.fsync(stream.fileno());os.posix_fadvise(stream.fileno(),0,0,os.POSIX_FADV_DONTNEED)
    package=ROOT/'seed.zip';pack(posts,media,package);publish(store,package,measure=True)
    # These seed inputs are scratch, like the worker's TemporaryDirectory.
    posts.unlink();package.unlink()
    assert len(load_snapshot(store)['items'])==SEED_POSTS
    release();record('seed_ready',posts=SEED_POSTS,sources=1317,text_repeats=TEXT_REPEATS,**measurement())
    fixture=ROOT/'fixtures';fixture.mkdir(exist_ok=True)
    for host in ('a','b'):
        # Two real parsed results of approximately 6 MiB each, near the 8 MiB
        # per-source spool ceiling and together below the 16 MiB assembly cap.
        when=datetime.now(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT')
        entries=[]
        for i in range(100):
            text=('Synthetic '+host+str(i)+' article text with verified publisher. ')*ARTICLE_REPEATS
            entries.append('<item><guid>fixture-'+host+'-'+str(i)+'</guid><link>https://'+host+'.fixture.invalid/post/'+str(i)+'</link><title>Fixture article '+str(i)+'</title><description>'+text+'</description><pubDate>'+when+'</pubDate></item>')
        (fixture/(host+'.fixture.invalid.xml')).write_text('<rss version="2.0"><channel><title>Fixture</title>'+''.join(entries)+'</channel></rss>')

def setup(store,schedule,journal):
    feed=FeedJournal(store,observe=lambda phase:record(phase,**measurement()))
    catalog=store.read_json('sources.json');feed.catalog=catalog
    comments=Comments(journal.db.connection);comments.sync(feed.snapshot['items'],catalog['sources'])
    state=store.read_json('collection-cursors.json') or {'schema':'argus-collection-cursors-v1','sources':{}}
    schedule.sync(catalog,state,{'rss'})
    return feed,comments,catalog,state

def phase(name):
    store=DiskStore();journal,schedule=connect();db=journal.db.connection
    try:
        if name=='collect':
            feed,comments,catalog,state=setup(store,schedule,journal)
            chosen=schedule.claim(time.time(),limit=64);assert len(chosen)==2, [s['id'] for s in chosen]
            assert schedule.metrics(time.time())['active']==2
            record('before_collection_reclaimed',**release())
            collector_processes=[]
            original=worker.subprocess.Popen
            def spawn(command,**kwargs):
                assert not set(kwargs['env'])&{'DATABASE_URL','ARGUS_DRIVE_OAUTH','ARGUS_JSONBIN_KEY'}
                assert command[1]=='/app/ops/collect/run.py'
                command=[command[0],'/validation/fixture_collector.py',*command[2:]]
                # Keep collector error/report evidence, no production contents.
                log=(ROOT/'collector.log').open('ab');kwargs.update(stdout=log,stderr=log)
                process=original(command,**kwargs);collector_processes.append(process)
                return process
            out=ROOT/'collection';out.mkdir()
            with patch.object(worker.subprocess,'Popen',side_effect=spawn):
                worker.collect({**catalog,'sources':chosen,'live_order':[s['id'] for s in chosen]},state,default_registry(),out,schedule)
            assert collector_processes and all(p.returncode==0 for p in collector_processes), 'collector child failed'
            rows=schedule.pending();assert len(rows)==2, schedule.metrics(time.time())
            record('collection_results',rows=[{'id':r['record']['source_id'],'status':r['record']['status'],'posts':len(r['posts']),'bytes':len(encoded(r))} for r in rows])
            assert all(r['record']['status']=='ok' and len(r['posts'])==100 for r in rows), 'fixture collection did not return 100 posts per source'
            assert schedule.spool_bytes()>3*1024**2
            assert store.read_json('collection-cursors.json') is None
            assert all(r['last_completed_at']==0 for r in db.execute('SELECT * FROM runtime_schedule WHERE enabled=1').fetchall())
            assert schedule.claim(time.time()+1000)==[], 'pending work was recollected'
            record('results_durable_before_process_exit',spool_bytes=schedule.spool_bytes(),**measurement())
            os._exit(73)
        elif name=='stage':
            assert count(db,'runtime_results')==2
            folder=ROOT/'assembly';folder.mkdir()
            batch=worker.assemble(schedule,folder);assert batch
            package,report=batch
            (ROOT/'replay-report.json').write_bytes(encoded(report));(ROOT/'replay.zip').write_bytes(package.read_bytes())
            pending=worker.Pending(journal,schedule);pending.stage(package,report)
            assert count(db,'runtime_pending')==1 and store.read_json('collection-cursors.json') is None
            record('package_durable_before_process_exit',package_bytes=package.stat().st_size,**measurement())
            os._exit(74)
        elif name=='lost_head':
            feed=FeedJournal(store);feed.catalog=store.read_json('sources.json')
            pending=worker.Pending(journal,schedule,feed);store.lose_head=True
            try:pending.recover(store)
            except OSError:pass
            else:raise AssertionError('lost head injection missed')
            assert store.read_json(HEAD)['last']==200
            assert store.read_json('collection-cursors.json') is None
            assert count(db,'runtime_pending')==1 and count(db,'runtime_results')==2
            record('lost_head_preserved_pending',feed_sequence=200,**measurement());os._exit(75)
        elif name=='lost_sql_ack':
            feed=FeedJournal(store);pending=worker.Pending(journal,schedule,feed)
            original=schedule.acknowledge
            def fail(report):
                original(report);raise OSError('injected interruption before SQL commit')
            with patch.object(schedule,'acknowledge',side_effect=fail):
                try:pending.recover(store)
                except OSError:pass
                else:raise AssertionError('SQL ack injection missed')
            assert store.read_json('collection-cursors.json')['incremental_sources']
            assert count(db,'runtime_pending')==1 and count(db,'runtime_results')==2
            assert all(r['last_completed_at']==0 for r in db.execute('SELECT * FROM runtime_schedule WHERE enabled=1').fetchall())
            record('sql_ack_rollback_preserved_pending',**measurement());os._exit(76)
        elif name=='recover_replay':
            # Match worker.run startup ordering: verify snapshot, recover pending
            # without a FeedJournal, then construct feed/index/comments.
            snapshot=load_snapshot(store);assert len(snapshot['items'])==SEED_POSTS+200
            del snapshot;release()
            pending=worker.Pending(journal,schedule);assert pending.recover(store)
            assert not pending.recover(store)
            record('after_pending_recovery_reclaimed',**release())
            feed,comments,catalog,state=setup(store,schedule,journal)
            assert count(db,'runtime_pending')==0 and count(db,'runtime_results')==0
            assert all(r['last_completed_at']>0 and r['lease_token'] is None for r in db.execute('SELECT * FROM runtime_schedule WHERE enabled=1').fetchall())
            checkpoint=store.read_json('collection-cursors.json');head=store.read_json(HEAD)
            assert len(checkpoint['incremental_sources'])==2 and head['last']==200
            report=json.loads((ROOT/'replay-report.json').read_bytes())
            feed.deliver(ROOT/'replay.zip',report)
            assert store.read_json(HEAD)==head
            assert len(feed.snapshot['items'])==SEED_POSTS+200
            assert len({p['id'] for p in feed.snapshot['items']})==SEED_POSTS+200
            replayed=store.read_json('collection-cursors.json')
            assert replayed['incremental_sources']==checkpoint['incremental_sources']
            assert replayed['incremental_polling']==checkpoint['incremental_polling']
            due=[r['next_check_at'] for r in db.execute('SELECT next_check_at FROM runtime_schedule WHERE enabled=1').fetchall()]
            assert schedule.claim(min(due)-1)==[]
            future=schedule.claim(max(due)+1);assert len(future)==2
            schedule.release_abandoned()
            comments.sync(feed.snapshot['items'],catalog['sources']);assert count(db,'comment_jobs')==SEED_POSTS+200
            assert feed.publish_analytics()
            assert feed.compact(force=True)
            record('verified_recovery_replay',archive_posts=SEED_POSTS+200,new_posts=200,feed_sequence=head['last'],checkpoint_sources=2,pending=0,duplicate_ids=0,**measurement())
            comments.close()
        elif name=='post_compaction_restart':
            feed=FeedJournal(store)
            assert len(feed.snapshot['items'])==SEED_POSTS+200
            assert len({p['id'] for p in feed.snapshot['items']})==SEED_POSTS+200
            assert feed.head['last']==200
            assert count(db,'runtime_pending')==0 and count(db,'runtime_results')==0
            assert len(store.read_json('collection-cursors.json')['incremental_sources'])==2
            record('independent_restart_verified',archive_posts=SEED_POSTS+200,**measurement())
        else:raise ValueError(name)
    finally:journal.close()

def browser_processes():
    found=[]
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            raw=path.read_bytes().split(b'\0')[0].decode(errors='replace')
            if '/ms-playwright/' in raw or Path(raw).name in {'chrome','chrome-headless-shell','chromium'}:
                stat=(path.parent/'stat').read_text().split(') ',1)[1].split()[0]
                if stat!='Z':found.append(int(path.parent.name))
        except (OSError,IndexError):pass
    return found

def verify():
    cgroup=Path('/sys/fs/cgroup')
    before=dict(line.split() for line in (ROOT/'memory.events.before').read_text().splitlines())
    cleanup=[json.loads(line) for line in (ROOT/'browser-cleanup.jsonl').read_text().splitlines()]
    assert cleanup and all(r['closed'] for r in cleanup)
    assert not browser_processes(),browser_processes()
    after=dict(line.split() for line in (cgroup/'memory.events').read_text().splitlines())
    page_sizes=[p.stat().st_size for p in (ROOT/'drive-test-store').glob('live-*.json') if p.name!='live-feed.json']
    assert page_sizes and max(page_sizes)<=20*1024**2
    if ARTICLE_REPEATS==1100:assert len(page_sizes)>=2
    record('journal_size_verified',page_sizes=page_sizes,max_page_bytes=max(page_sizes),large_publication=ARTICLE_REPEATS==1100)
    peak=int((cgroup/'memory.peak').read_text());headroom=805306368-peak
    record('full_cycle_resource_summary',python=platform.python_version(),container_peak_bytes=peak,headroom_bytes=headroom,memory_events_before=before,memory_events_after=after,cpu_max=(cgroup/'cpu.max').read_text().strip(),browser_processes=browser_processes(),browser_cleanup_records=cleanup,synthetic=True,network='none',production_credentials=False)
    for key in ('oom','oom_kill','max'):assert int(after[key])-int(before[key])==0,(key,before,after)
    assert headroom>=96*1024**2,headroom
    record('full_cycle_passed',seed_posts=SEED_POSTS,sources=1317,text_repeats=TEXT_REPEATS,article_repeats=ARTICLE_REPEATS)

if __name__=='__main__':
    for key in ('ARGUS_DRIVE_OAUTH','ARGUS_DRIVE_FOLDER_ID','ARGUS_JSONBIN_KEY','ARGUS_JSONBIN_BIN_ID','DATABASE_URL','TYPESAFE_API_KEY'):
        assert not os.getenv(key), 'production-style credential present'
    assert sys.version_info[:2]==(3,12)
    cgroup=Path('/sys/fs/cgroup')
    assert int((cgroup/'memory.max').read_text())==805306368
    assert (cgroup/'memory.swap.max').read_text().strip()=='0'
    if sys.argv[1]=='seed':
        (ROOT/'memory.events.before').write_text((cgroup/'memory.events').read_text());seed()
    elif sys.argv[1]=='verify':verify()
    elif sys.argv[1]=='resources':
        record('resource_snapshot',memory_events=(cgroup/'memory.events').read_text(),memory_stat={k:int(v) for k,v in (line.split() for line in (cgroup/'memory.stat').read_text().splitlines()) if k in ('anon','file','file_dirty','file_writeback','shmem')},**measurement())
    else:phase(sys.argv[1])
