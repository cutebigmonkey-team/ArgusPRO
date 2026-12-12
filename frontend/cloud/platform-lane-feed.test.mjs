import {isYandexNewsroom} from './catalog.mjs';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {createJournal,createPlatformPreviewCache,isOfficialSocialPost,mergeLiveFeedRows,officialSocialRows,startupPlatformRows} from './journal.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

const sha=payload=>createHash('sha256').update(payload).digest('hex');
const now=Date.now();
const stamp=ms=>new Date(now-ms).toISOString();
const head=(last=300)=>({id:'verifiedHead01',sha:'a'.repeat(64),first:100,last});
const row=(id,platform='ok',ms=1000,extra={})=>({id,platform,origin:'general',
  published_at:stamp(ms),text:id,source_id:'sourceFixture',url:'https://example.com/'+id,files:[],...extra});
const create=(payload,pointer=head(),time=0)=>{const bytes=JSON.stringify(payload);
  return {schema:1,head:pointer,generated_at:stamp(time),payload:bytes,sha256:sha(bytes)};
};
const rows=Array.from({length:128},(_,i)=>row('ok-'+i,'ok',1000+i));
const dsns=[row('dsns-ok','ok',2000,{origin:'dsns'})];
globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{authBaseUrl:'https://auth.fixture.invalid'}};
globalThis.location={protocol:'https:',hostname:'fixture.invalid'};
const drive=await import('./drive.mjs');

test('MAX, RuTube and Yandex platform feeds keep ownership, origin and analytics counts separate',async()=>{
  for(const platform of ['max','rutube','yandex']){
    const other=platform==='max'?'rutube':'max';
    const general=row(platform+'-general',platform,1000);
    const unit=row(platform+'-unit',platform,2000,{origin:'dsns'});
    const wire=create({general:[general],dsns:[unit]});
    const feed=await drive.verifyPlatformFeed(platform,wire,now);
    await assert.rejects(drive.verifyPlatformFeed(other,wire,now));
    const api=createWorkspaceData({items:[...feed.items,general,row(other,other)]});
    const get=path=>JSON.parse(api(path+'&platform='+platform)).body;
    assert.deepEqual(get('/api/posts?pagination=cursor&origin=all').posts.map(p=>p.id),[general.id,unit.id]);
    assert.deepEqual(get('/api/posts?pagination=cursor&origin=dsns').posts.map(p=>p.id),[unit.id]);
    assert.equal(get('/api/analytics/summary?origin=general').totalPosts,1);
    assert.equal(get('/api/analytics/summary?origin=dsns').totalPosts,1);
  }
});

test('only selected public platform preview is fetched through authenticated Drive; real cursor returns 50/50/28',async t=>{
  const wire=create({general:rows,dsns});
  const calls=[];let auth=0;
  t.mock.method(globalThis,'fetch',async (url,options)=>{
    const {pathname,searchParams}=new URL(url);
    calls.push(pathname);
    assert.equal(options.cache,'no-store');
    if(pathname==='/api/auth/login')return Response.json({authenticated:true,username:'fixture',session_token:'fixture-'+(++auth),expires_in:3600});
    if(pathname==='/api/drive/named/platform-feed-ok.json')return Response.json({file:{id:'fixtureLane01',version:'77'}});
    if(pathname==='/api/drive/file/fixtureLane01/media'){
      assert.equal(searchParams.get('limit'),String(1024*1024));
      return Response.json(wire);
    }
    assert.fail(pathname);
  });
  await drive.passwordSignIn('fixture','fixture');
  try{
    assert.equal(await drive.readPlatformFeed('reddit'),null);
    assert.equal(await drive.readPlatformFeed('../../source'),null);
    const feed=await drive.readPlatformFeed('ok');
    assert.deepEqual(feed.head,head());
    const feedApi=createWorkspaceData({items:feed.items,packages:[]});
    const page=(next,origin='general')=>JSON.parse(feedApi('/api/posts?pagination=cursor&limit=50&platform=ok&origin='+
      origin+(next?'&cursor='+encodeURIComponent(next):''))).body;
    let next;const pages=[],ids=[];
    do{
      const p=page(next);pages.push(p.posts.length);ids.push(...p.posts.map(x=>x.id));next=p.nextCursor;
    }while(next);
    assert.deepEqual(pages,[50,50,28]);
    assert.deepEqual(ids,rows.map(x=>x.id));
    assert.deepEqual(page(null,'dsns').posts.map(x=>x.id),['dsns-ok']);
    assert.equal(await drive.readPlatformFeed('ok'),feed);
    await drive.passwordSignIn('second-account','fixture');
    assert.notEqual(await drive.readPlatformFeed('ok'),feed);
    assert.deepEqual(calls,[
      '/api/auth/login','/api/drive/named/platform-feed-ok.json','/api/drive/file/fixtureLane01/media',
      '/api/drive/named/platform-feed-ok.json','/api/auth/login','/api/drive/named/platform-feed-ok.json',
      '/api/drive/file/fixtureLane01/media'
    ]);
  }finally{drive.clearSession();}
});

test('platform protocol rejects forged checksum, lane, origin, duplicate, 151st row and imprecise or invalid order',async()=>{
  const micro=stamp(2000).replace(/\.(\d{3})Z$/,'.$1'+'001Z');
  const micro2=stamp(2000).replace(/\.(\d{3})Z$/,'.$1'+'002Z');
  const a=row('a','ok',2000,{published_at:micro2}), b=row('b','ok',2000,{published_at:micro});
  assert.equal((await drive.verifyPlatformFeed('ok',create({general:[a,b],dsns}),now)).items.length,3);
  const c={...b,published_at:micro2};
  assert.equal((await drive.verifyPlatformFeed('ok',create({general:[c,a],dsns}),now)).items.length,3);
  for(const bad of [
    {...create({general:rows,dsns}),sha256:'d'.repeat(64)},
    create({general:[row('wx','x')],dsns}),
    create({general:dsns,dsns}),
    create({general:[rows[0],rows[0]],dsns}),
    create({general:[{...rows[0],published_at_precision:'approximate'}],dsns}),
    create({general:[{...rows[0],published_at:'2026-12-05'}],dsns}),
    create({general:[{...rows[0],published_at:stamp(-1)}],dsns}),
    create({general:Array.from({length:151},(_,i)=>row('post-'+i,'ok',1000+i)),dsns}),
    create({general:[b,a],dsns}),create({general:[a,c],dsns}),
  ])await assert.rejects(drive.verifyPlatformFeed('ok',bad,now));
});

test('lane cache is on-demand, monotonic independent from global head, and isolated on reset',async()=>{
  let time=0, count=0, read;
  const cache=createPlatformPreviewCache(async platform=>{assert.equal(platform,'ok');count++;return read();},{now:()=>time,revalidateMs:30});
  const old=Object.freeze({head:head(150),sha:'old',generatedAt:500,items:rows});
  const newer={...old,head:head(160),sha:'new',generatedAt:600};
  let updates=0;
  const request=()=>cache.request('ok',()=>updates++);
  read=()=>old;
  const pending=request();
  assert.equal(request(),pending);
  await pending;
  assert.equal(cache.peek('ok'),old);
  assert.equal(request(),null);
  time=30;read=()=>newer;await request();
  time=60;read=()=>old;await request();
  time=90;read=()=>null;await request();
  assert.equal(cache.peek('ok'),newer);
  assert.equal(updates,2);
  assert.equal(count,4);
  time=120;
  let resolve;
  read=()=>new Promise(r=>resolve=r);
  const stale=request();await Promise.resolve();cache.reset();resolve(newer);await stale;
  assert.equal(cache.peek('ok'),null);
});

test('existing platform route prefers authenticated dedicated page without globally replacing compact chronology',()=>{
  const workspace=readFileSync(new URL('./workspace.mjs',import.meta.url),'utf8');
  const dedicated=workspace.indexOf('startupSelectedPlatformPosts(path)||startupHotPosts(path)');
  assert.ok(dedicated>=0);
  assert.ok(workspace.includes('let items=lane.items, head=lane.head, tail=liveWindow;'));
  assert.ok(workspace.includes('hotHeadKey(startupFeedHead)===hotHeadKey(head)'));
  assert.ok(workspace.includes('const scoped=startupResponse(items,head,tail);'));
  assert.ok(workspace.includes('if(!startupSelectedPlatform||'));
});

// Exercise the same synchronous request and preview handlers as the WASM app.
// Only Drive reads and the surrounding browser shell are stubbed.
function previewRoute(index,lanes,{hot=null,journal=null,liveWindow=null,feedLoad=null,activeSnapshot=null}={}){
  const workspace=readFileSync(new URL('./workspace.mjs',import.meta.url),'utf8');
  const section=(start,end)=>workspace.slice(workspace.indexOf(start),workspace.indexOf(end,workspace.indexOf(start)));
  let historyReads=0;
  const context={
    isYandexNewsroom,URL,URLSearchParams,location:{hash:'#/feed'},generation:1,initialFeedPending:true,startupFeedBlocked:false,
    archiveDemanded:false,booted:false,onFeedRoute:()=>true,scheduleChrome(){},
    demandHistory(){context.archiveDemanded=true;historyReads++;},feedUnread:{observe(){}},
    drive:{hasPlatformFeed:drive.hasPlatformFeed,readPlatformFeed:async platform=>{
      const lane=lanes.get(platform);if(lane instanceof Error)throw lane;
      return lane;
    }},
    createPlatformPreviewCache,isOfficialSocialPost,mergeLiveFeedRows,officialSocialRows,startupPlatformRows,
    sources:[],control:{preferences:()=>({})},createWorkspaceData,liveWindow,feedLoad,activeSnapshot,
    startupFeedItems:index.items,startupFeedHead:index.head,response:()=>assert.fail('full archive still pending')
  };
  const api=runInNewContext([
    section('function holdStartupPosts(','const unreadMax'),
    'const app={authenticated:true,',section('  response(path) {','  archiveSnapshot() {'),'};',
    section('function startupResponse(','function requestHotStartupFeed('),
    '({app,platformPreview,init(hot,journal){',
    'if(hot)startupHot={key:hotHeadKey(hot.head),feed:hot,responses:new Map()};',
    'startupJournalPlatforms=journal;refreshStartupView();}})'
  ].join('\n'),context);
  api.init(hot,journal);
  return {
    load:platform=>api.platformPreview.request(platform),
    historyReads:()=>historyReads,
    visibleCount:()=>context.startupFeedCounts.general,
    page(platform='',origin='all',cursor='',search=''){
      context.location.hash=origin==='dsns'?'#/dsns':'#/feed';
      const path='/api/posts?pagination=cursor&limit=50&origin='+origin+(search?'&search='+encodeURIComponent(search):'')+
        (platform?'&platform='+platform:'')+(cursor?'&cursor='+encodeURIComponent(cursor):'');
      return JSON.parse(api.app.response(path)).body;
    }
  };
}

test('a selected sparse feed recovers missing history once, without forcing a replay on initial load or navigation',async()=>{
  const index=await drive.verifyRecentFeed(create({general:[row('latest','telegram')],dsns:[]},head(101)),now);
  for(const platform of ['instagram','vk','facebook','x','yandex']){
    const preview=row('public',platform);
    const feed=async (entries,at)=>drive.verifyPlatformFeed(platform,create({general:entries,dsns:[]},head(at)),now);
    const hot=await drive.verifyHotFeed(create({general:index.items,dsns:[],byPlatform:{[platform]:{general:[preview]}}},index.head),now);
    for(const lane of [undefined,await feed([],101),await feed([preview],100),new Error('temporarily unavailable')]){
      const lanes=new Map([[platform,lane]]);
      const api=previewRoute(index,lanes,{hot});
      assert.deepEqual(api.page().posts.map(p=>p.id),['latest']);
      assert.equal(api.historyReads(),0);
      assert.deepEqual(api.page(platform).posts.map(p=>p.id),['public']);
      await api.load(platform);
      api.page(platform);
      await Promise.resolve();
      assert.equal(api.historyReads(),1,platform);
    }
    const ready=previewRoute(index,new Map([[platform,await feed([preview],101)]]));
    ready.page(platform);await ready.load(platform);
    assert.equal(ready.historyReads(),0);
    const changed=previewRoute(index,new Map());
    changed.page(platform);changed.page();await changed.load(platform);
    assert.equal(changed.historyReads(),0,'user switched back to the unfiltered feed');
  }
});

test('a complete first page from the index defers the full replay until its final cursor',async()=>{
  const posts=Array.from({length:55},(_,i)=>row('quiet-'+i,'facebook',1000+i));
  const index=await drive.verifyRecentFeed(create({general:posts,dsns:[]}),now);
  const api=previewRoute(index,new Map());
  const first=api.page('facebook');
  assert.equal(first.posts.length,50);
  assert.ok(first.nextCursor);
  await api.load('facebook');await new Promise(setImmediate);
  assert.equal(api.historyReads(),0);
  const last=api.page('facebook','all',first.nextCursor);
  assert.equal(last.posts.length,5);
  assert.equal(last.nextCursor,null);
  assert.equal(api.historyReads(),1);
});

test('sparse filters render checked pages during replay without promoting stale base rows or changing All posts',async()=>{
  const recent=row('latest','telegram'),anchor=head(899990);
  const base={items:[row('not-yet-verified','instagram')],packages:[],live_checkpoint:anchor};
  const next={...head(899991),first:899991};
  const latest={...head(900000),first:899992};
  const index=await drive.verifyRecentFeed(create({general:[recent],dsns:[]},latest),now);
  const feedLoad={};
  const api=previewRoute(index,new Map(),{feedLoad,activeSnapshot:base});
  const ids=(p,origin='general',search='')=>api.page(p,origin,'',search).posts.map(r=>r.id);
  const checked=[row('visible-ig','instagram'),row('visible-fb','facebook'),row('visible-x','x'),
    row('official','facebook',3000,{origin:'dsns'}),row('public','facebook',4000,{origin:'unknown'}),
    row('moved','facebook'),row('moved','rss'),row('sample','instagram',2000,{sample:true}),
    row('snippet','x',2000,{capture_mode:'search_preview'})];
  await createJournal()(base,latest,async cursor=>{
    if(cursor.last===latest.last)return {items:checked,previous:next,updated_at:stamp(0)};
    assert.deepEqual(ids('instagram'),['visible-ig']);
    assert.deepEqual(ids('facebook'),['visible-fb','public']);
    assert.deepEqual(ids('facebook','dsns'),['official']);
    assert.deepEqual(ids('facebook','general','visible'),['visible-fb']);
    assert.deepEqual(ids('x'),['visible-x']);
    assert.deepEqual(ids(''),['latest']);
    assert.equal(api.visibleCount(),1);
    return {items:[row('older','instagram',5000)],previous:anchor,updated_at:stamp(1000)};
  },(progress,lookup,preview)=>Object.assign(feedLoad,progress,{lookup,preview}));
  assert.deepEqual(ids('instagram'),['visible-ig','older']);
  feedLoad.preview={...feedLoad.preview,sha:'b'.repeat(64)};
  assert.deepEqual(ids('instagram'),[]);
});

test('a resumed replay keeps bounded originals, rejects moved IDs and respects newer live revisions',async()=>{
  const journal=createJournal(),base={items:[],packages:[],live_checkpoint:head(300)};
  const gap={...head(301),first:301},first={...head(456),first:302},second={...head(458),first:457};
  const posts=Array.from({length:152},(_,i)=>row('entry-'+i,'x',5000-i));
  posts.push(row('official','x',2300,{origin:'dsns'}),row('moved','x'),row('changed','x'));
  const feedLoad={};
  const progress=(value,lookup,preview)=>Object.assign(feedLoad,value,{lookup,preview});
  await assert.rejects(journal(base,first,async ref=>{
    if(ref.last===first.last)return {items:posts,previous:gap,updated_at:stamp(0)};
    throw Object.assign(new Error('retry'),{status:503});
  },progress));
  assert.equal(feedLoad.preview.platformRows('x').length,151);
  const index=await drive.verifyRecentFeed(create({general:[row('changed','x'),row('moved','x')],dsns:[]},first),now);
  const liveWindow={head:head(459),entries:[{sequence:459,row:row('changed','x',1000,{text:'live'})}]};
  await journal(base,second,async ref=>{
    if(ref.last===second.last)return {items:[row('changed','x',1000,{text:'update'}),row('moved','rss')],previous:first,updated_at:stamp(0)};
    assert.equal(ref.last,gap.last);
    const ids=feedLoad.preview.platformRows('x').map(p=>p.id);
    assert.ok(ids.includes('official'));
    assert.ok(!ids.includes('moved'));
    assert.ok(ids.length<=151);
    const api=previewRoute(index,new Map(),{feedLoad,liveWindow});
    const page=api.page('x');
    assert.ok(page.nextCursor);
    assert.equal(page.posts.find(p=>p.id==='changed').text,'live');
    assert.ok(page.posts.every(p=>p.id!=='moved'));
    assert.equal(api.page('x','all',page.nextCursor).posts.length,50);
    return {items:[row('older','x',8000)],previous:base.live_checkpoint,updated_at:stamp(3000)};
  },progress);
});

test('an empty or lagging platform preview cannot hide a visible All posts result',async()=>{
  for(const platform of ['facebook','instagram','threads','tiktok','youtube','x','vk','ok','mailru','max','rutube','yandex']){
    const fresh=row('fresh',platform);
    const index=await drive.verifyRecentFeed(create({general:[fresh],dsns:[]},head(101)),now);
    const lane=await drive.verifyPlatformFeed(platform,create({general:[],dsns:[]},head(100)),now);
    const api=previewRoute(index,new Map([[platform,lane]]));
    const ids=()=>api.page(platform).posts.map(p=>p.id);
    assert.deepEqual(ids(),['fresh']);
    await api.load(platform);
    assert.deepEqual(ids(),['fresh'],platform);
  }
});

test('fresh index, HOT and journal rows extend quieter lanes without changing global ranking or cursors',async()=>{
  const platform='max';
  const first=row('latest',platform,1000);
  const moved=row('moved','telegram',1500);
  const official=row('unit',platform,2000,{origin:'dsns'});
  const index=await drive.verifyRecentFeed(create({general:[first,moved],dsns:[official]}),now);
  const hot=await drive.verifyHotFeed(create({general:[first,moved],dsns:[official],
    byPlatform:{max:{general:[row('hot',platform,2500)]}}}),now);
  const journal={head:index.head,rows:new Map([[platform,[row('journal',platform,3000)]]])};
  const older=Array.from({length:98},(_,i)=>row('older-'+i,platform,4000+i));
  for(const checkpoint of [head(299),head()]){
    const lane=await drive.verifyPlatformFeed(platform,create({general:[
      {...first,text:'outdated'}, {...moved,platform}, ...older],dsns:[]},checkpoint),now);
    const api=previewRoute(index,new Map([[platform,lane]]),{hot,journal});
    const ids=page=>page.posts.map(p=>p.id);
    const unfiltered=ids(api.page());
    assert.deepEqual(ids(api.page(platform)),['latest','unit','hot','journal']);
    await api.load(platform);
    const p1=api.page(platform),p2=api.page(platform,'all',p1.nextCursor),p3=api.page(platform,'all',p2.nextCursor);
    assert.deepEqual([p1,p2,p3].map(p=>p.posts.length),[50,50,2]);
    assert.deepEqual([p1,p2,p3].flatMap(ids),['latest','unit','hot','journal',...older.map(r=>r.id)]);
    assert.equal(p1.posts[0].text,first.text);
    assert.deepEqual(ids(api.page(platform,'dsns')),['unit']);
    assert.equal(api.page(platform,'general').totalMatched,101);
    assert.deepEqual(ids(api.page()),unfiltered);
  }
});

test('the newest verified revision wins across a platform, index, and live updates',async()=>{
  const platform='rutube';
  const common=row('common',platform),quiet=row('quiet',platform,2000);
  const lane=await drive.verifyPlatformFeed(platform,create({general:[common,quiet],dsns:[]},head(110)),now);
  for(const seq of [105,110,115]){
    const index=await drive.verifyRecentFeed(create({general:[{...common,text:'index'}],dsns:[]},head(seq)),now);
    for(const last of [109,113,120]){
      const liveWindow={head:head(last),entries:[
        {sequence:last,row:{...common,text:'tail'}},{sequence:last-1,row:{...quiet,text:'edited quiet'}}
      ]};
      const api=previewRoute(index,new Map([[platform,lane]]),{liveWindow});
      await api.load(platform);
      const text=last>Math.max(110,seq)?'tail':seq>=110?'index':'common';
      assert.deepEqual(api.page(platform).posts.map(p=>p.text),[text,last>111?'edited quiet':'quiet'],[seq,last].join('/'));
    }
  }
});

test('verified undated originals reach both feeds by discovery time and keep publication unknown',async()=>{
  const known=row('dated','tiktok',15000);
  const unknown=row('later-discovery','tiktok',0,{published_at:null,discovered_at:stamp(1000)});
  const withExtra=(extraRows,transform=x=>x)=>{
    const envelope=create({general:[known],dsns:[]});
    const payload=JSON.stringify(transform({base:envelope.sha256,head:envelope.head,items:extraRows}));
    return {...envelope,undated:{payload,sha256:sha(payload)}};
  };
  for(const verify of [e=>drive.verifyPlatformFeed('tiktok',e,now),e=>drive.verifyRecentFeed(e,now)]){
    const feed=await verify(withExtra([unknown]));
    const api=createWorkspaceData({items:feed.items,packages:[]});
    const first=JSON.parse(api('/api/posts?pagination=cursor&limit=1&origin=general&platform=tiktok')).body;
    assert.equal(first.posts[0].id,unknown.id);
    assert.equal(first.posts[0].publishedAt,'');
    assert.equal(first.posts[0].discoveredAt,unknown.discovered_at);
    const next=JSON.parse(api('/api/posts?pagination=cursor&limit=1&origin=general&platform=tiktok&cursor='+encodeURIComponent(first.nextCursor))).body;
    assert.deepEqual(next.posts.map(p=>p.id),[known.id]);
    assert.notEqual(feed.sha,withExtra([unknown]).sha256);
    await assert.rejects(verify(withExtra([{...unknown,id:known.id}])));
    await assert.rejects(verify(withExtra([{...unknown,discovered_at:stamp(-5000)}])));
    await assert.rejects(verify(withExtra([unknown],g=>({...g,head:{...g.head,last:501}}))));
    await assert.rejects(verify(withExtra([unknown],g=>({...g,base:'0'.repeat(64)}))));
    const corrupted=withExtra([unknown]);corrupted.undated.sha256='0'.repeat(64);
    await assert.rejects(verify(corrupted));
  }
  await assert.rejects(drive.verifyPlatformFeed('tiktok',withExtra([{...unknown,platform:'vk'}]),now));
});

test('unclassified originals retain their origin in the general feed and stay out of the official feed',async()=>{
  const base=create({general:[],dsns:[]});
  const old=row('public-original','facebook',1000,{origin:'unknown'});
  function envelope(items){
    const payload=JSON.stringify({base:base.sha256,head:base.head,items});
    return {...base,unclassified:{payload,sha256:sha(payload)}};
  }
  const read=wire=>drive.verifyPlatformFeed('facebook',wire,now);
  const feed=await read(envelope([old]));
  const api=createWorkspaceData({items:feed.items,packages:[]});
  const posts=scope=>JSON.parse(api('/api/posts?pagination=cursor&origin='+scope)).body.posts;
  assert.deepEqual(posts('general').map(p=>[p.id,p.origin]),[[old.id,'unknown']]);
  assert.deepEqual(posts('dsns'),[]);
  await assert.rejects(read(envelope([old,old])));
  await assert.rejects(read(envelope([{...old,origin:'dsns'}])));
  await assert.rejects(read(envelope([{...old,platform:'youtube'}])));
});

test('verified priority posts remain searchable beyond the chronological prefix in Telegram and All posts',async()=>{
  const general=[row('new','telegram',100,{url:'https://t.me/other_news/5',text:'@ssternenko @lachentyt'})];
  const priority=['lachentyt','ssternenko'].map((name,i)=>row(name,'telegram',10000+i,{url:'https://t.me/'+name+'/42',text:'новини'}));
  const verify=extra=>drive.verifyRecentFeed(create({general,dsns:[],priority:extra}),now);
  const index=await verify(priority);
  const hot=await drive.verifyHotFeed(create({general:[...general,row('mid','telegram',500),priority[0]],dsns:[],byPlatform:{}}),now);
  const view=previewRoute(index,new Map(),{hot});
  for(const origin of ['all','general']){
    for(const platform of ['','telegram']){
      assert.deepEqual(view.page(platform,origin).posts.map(p=>p.id),['new','mid','lachentyt','ssternenko']);
      for(const handle of ['lachentyt','ssternenko']){
        const posts=view.page(platform,origin,'','@'+handle).posts;
        assert.deepEqual(posts.map(p=>p.id),[handle]);
      }
    }
  }
  assert.deepEqual(view.page('telegram','dsns').posts,[]);
  for(const change of [{url:'https://t.me/ssternenko_fake/42'},{platform:'x'},{origin:'dsns'},
      {source_match:'search_query_only'},{id:'new'},{published_at_is_estimated:true},{published_at:stamp(-120000)}])
    await assert.rejects(verify([{...priority[0],...change}]));
  await assert.rejects(verify(Array.from({length:11},(_,i)=>({...priority[0],url:'https://t.me/lachentyt/'+i,id:'id'+i}))));
});

test('a verified newsroom-only Yandex page requests archive history and keeps Dzen preview posts',async()=>{
  const company=row('company','yandex',1000,{url:'https://yandex.ru/company/news/test'});
  const channel=row('channel','yandex',2000,{url:'https://dzen.ru/a/abc123'});
  const index=await drive.verifyRecentFeed(create({general:[company,channel],dsns:[]}),now);
  const lane=await drive.verifyPlatformFeed('yandex',create({general:[company],dsns:[]}),now);
  assert.deepEqual(lane.items,[]);
  const api=previewRoute(index,new Map([['yandex',lane]]));
  assert.deepEqual(api.page().posts.map(p=>p.id),['channel']);
  assert.equal(api.visibleCount(),1);
  api.page('yandex');
  await api.load('yandex');
  assert.deepEqual(api.page('yandex').posts.map(p=>p.id),['channel']);
  await Promise.resolve();
  assert.equal(api.historyReads(),1);
  await assert.rejects(drive.verifyPlatformFeed('yandex',create({general:[company,company],dsns:[]}),now));
});

test('retired releases do not add to unread counts on archive refresh',()=>{
  const source=readFileSync(new URL('./workspace.mjs',import.meta.url),'utf8');
  const create=runInNewContext(source.slice(source.indexOf('const unreadMax='),source.indexOf('const feedUnread='))+'\ncreateUnreadState',
    {isYandexNewsroom,isOfficialSocialPost});
  const state=create(()=>null,()=>now);
  const items=[row('press','yandex',1000,{capture_mode:'yandex_newsroom'}),row('publisher','yandex')];
  state.observe(items,items);
  assert.equal(state.count(),1);
  assert.equal(state.unread('publisher'),true);
  assert.equal(state.unread('press'),false);
});

test('channel lookup can read a verified base and checked journal updates before full archive hydration',async()=>{
  const original=(id,n)=>row(id,'telegram',n*1000,{source_name:'Лачен пише',url:'https://t.me/lachentyt/'+n});
  const recent=original('recent',1), archived=original('archived',44), moved=original('moved',33);
  const index=await drive.verifyRecentFeed(create({general:[recent],dsns:[]}),now);
  const base={items:[archived,moved,original('recent',66)],packages:[],live_checkpoint:head(300)};
  const find=(opts={},name='@lachentyt',origin='all')=>previewRoute(index,new Map(),opts)
    .page('',origin,'',name).posts.map(p=>p.id);
  assert.deepEqual(find({activeSnapshot:base}),['recent','moved','archived']);
  assert.deepEqual(find({activeSnapshot:base},''),['recent']);
  assert.deepEqual(find({activeSnapshot:base},'@lachentyt','dsns'),[]);
  let preview;
  await createJournal()(base,{...head(302),first:301},async()=>({
    items:[{...moved,platform:'rss',url:'https://example.com/changed'},original('journal',3)],
    previous:base.live_checkpoint,updated_at:stamp(10)
  }),(_progress,_lookup,value)=>{preview=value;});
  const feedLoad={preview};
  assert.deepEqual(find({feedLoad}),['recent','journal','archived']);
  assert.deepEqual(find({feedLoad},'лачен'),['recent','journal','archived']);
  assert.deepEqual(find({feedLoad},'@ssternenko'),[]);
  assert.deepEqual(find({feedLoad:{preview:{...preview,last:300,sha:'f'.repeat(64)}}}),['recent']);
});
