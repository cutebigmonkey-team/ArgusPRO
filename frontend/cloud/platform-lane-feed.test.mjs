import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {createPlatformPreviewCache} from './journal.mjs';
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

test('MAX and RuTube platform feeds keep ownership, origin and analytics counts separate',async()=>{
  for(const platform of ['max','rutube']){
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
  assert.ok(workspace.includes('let items=lane.items;'));
  assert.ok(workspace.includes('hotHeadKey(startupFeedHead)===hotHeadKey(lane.head)'));
  assert.ok(workspace.includes('const scoped=startupResponse(items,lane.head);'));
  assert.ok(workspace.includes('if(!startupSelectedPlatform||'));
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
