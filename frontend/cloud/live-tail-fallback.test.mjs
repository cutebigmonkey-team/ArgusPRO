import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';

const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const item=(id)=>({id,platform:'rss',text:id,files:[],observed_at:'2026-12-03T00:00:00Z'});
const base={items:[item('compacted-post')],packages:[]};
const makePage=(last,id,previous=null)=>{
  const bytes=JSON.stringify({items:[item('live-post-'+last)],previous,updated_at:'2026-12-03T00:00:00Z'});
  return {page:{first:last,last,id,sha:sha(bytes)},bytes};
};
const first=makePage(1,'fixturePage01');
const second=makePage(2,'fixturePage02',first.page);
globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{authBaseUrl:'https://auth.fixture.invalid'}};
globalThis.location={protocol:'https:',hostname:'fixture.invalid'};
const drive=await import('./drive.mjs');

test('archive retries preserve verified LIVE results without accepting partial or unauthorized updates',async t=>{
  let head=first.page, headStatus=200, partStatus=200;
  t.mock.method(globalThis,'fetch',async (url)=>{
    const {pathname}=new URL(url);
    if(pathname==='/api/auth/login') return Response.json({authenticated:true,username:'Franchuk',session_token:'fixture-session',expires_in:3600});
    if(pathname==='/api/auth/logout') return Response.json({authenticated:false});
    if(pathname==='/api/drive/named/live-feed.json')return headStatus===200
      ?Response.json({file:{id:'fixtureHead01'}}):Response.json({error:'fixture failure'},{status:headStatus});
    if(pathname==='/api/drive/file/fixtureHead01/media')return Response.json(head);
    if(pathname==='/api/drive/file/fixturePage01/media')return new Response(first.bytes);
    if(pathname==='/api/drive/file/fixturePage02/media')return partStatus===200
      ?new Response(second.bytes):Response.json({error:'fixture failure'},{status:partStatus});
    assert.fail(pathname);
  });
  await drive.passwordSignIn('fixture','fixture');
  const read=(b=base)=>drive.readArchive(Promise.resolve(b));
  const ids=s=>s.items.map(p=>p.id);
  assert.deepEqual(ids(await read()),['compacted-post','live-post-1']);
  head=second.page;
  partStatus=503;
  const failedPage=await read();
  assert.equal(failedPage.live_degraded,'page_read_http_503');
  assert.equal(failedPage.liveSequence,1);
  assert.deepEqual(ids(failedPage),['compacted-post','live-post-1']);
  headStatus=502;
  const failedHead=await read();
  assert.equal(failedHead.live_degraded,'head_lookup_http_502');
  assert.deepEqual(ids(failedHead),['compacted-post','live-post-1']);
  const newBase={items:[item('unrelated-base')],packages:[]};
  assert.deepEqual(ids(await read(newBase)),['unrelated-base']);
  headStatus=200;
  partStatus=200;
  const recovered=await read();
  assert.equal(recovered.liveSequence,2);
  assert.equal(recovered.live_degraded,undefined);
  assert.deepEqual(ids(recovered),['compacted-post','live-post-1','live-post-2']);
  headStatus=401;
  await assert.rejects(read(),{status:401});
  await drive.passwordSignIn('fixture','fixture');
  headStatus=503;
  assert.deepEqual(ids(await read()),['compacted-post']);
});

test('cold catch-up resumes over verified pages without exposing a partial tail or crossing sessions',async t=>{
  const third=makePage(3,'fixturePage03',second.page);
  let status=503, head=second.page;
  const reads=[];
  t.mock.method(globalThis,'fetch',async url=>{
    const {pathname}=new URL(url);
    if(pathname==='/api/auth/login') return Response.json({authenticated:true,username:'Franchuk',session_token:'fixture-session',expires_in:3600});
    if(pathname==='/api/auth/logout') return Response.json({authenticated:false});
    if(pathname==='/api/drive/named/live-feed.json')return Response.json({file:{id:'fixtureHead01'}});
    if(pathname==='/api/drive/file/fixtureHead01/media')return Response.json(head);
    const match=pathname.match(/fixturePage0([123])/);
    assert.ok(match);
    const n=Number(match[1]);reads.push(n);
    if(n===1 && status!==200)return Response.json({error:'temporary failure'},{status});
    return new Response([first,second,third][n-1].bytes);
  });
  await drive.passwordSignIn('fixture','fixture');
  const progress=[];
  const read=()=>drive.readArchive(Promise.resolve(base),(value,lookup,preview)=>{
    assert.equal(preview.sha,head.sha);
    assert.equal(preview.last,head.last);
    assert.equal([...preview.rows()].length,value.verified);
    progress.push(value);
    if(value.verified)assert.equal(lookup('live-post-'+head.last)?.id,'live-post-'+head.last);
  });
  assert.deepEqual((await read()).items.map(x=>x.id),['compacted-post']);
  assert.deepEqual(progress,[{verified:0,total:2,pages:0},{verified:1,total:2,pages:1}]);
  assert.deepEqual(reads,[2,1,1]);
  head=third.page;
  progress.length=0;
  assert.equal((await read()).live_degraded,'page_read_http_503');
  // A new head starts a fresh traversal, even with a verified page in cache.
  assert.deepEqual(progress.map(p=>[p.verified,p.total]),[[0,3],[1,3],[2,3]]);
  assert.equal(progress.at(-1).skipped,1);
  assert.deepEqual(reads,[2,1,1,3,1,1]);
  status=200;
  progress.length=0;
  const completed=await read();
  // Retrying this exact chain must not reset visible progress to zero.
  assert.deepEqual(progress,[{verified:2,total:3,pages:2},{verified:3,total:3,pages:3}]);
  assert.deepEqual(reads,[2,1,1,3,1,1,1]);
  assert.equal(completed.liveSequence,3);
  assert.deepEqual(completed.items.map(x=>x.id),['compacted-post','live-post-1','live-post-2','live-post-3']);
  drive.clearSession();
  await drive.passwordSignIn('fixture','fixture');
  status=503;
  assert.equal((await read()).live_degraded,'page_read_http_503');
  status=401;
  await assert.rejects(read(),{status:401});
  await drive.passwordSignIn('fixture','fixture');
  status=200;
  reads.length=0;
  await read();
  assert.deepEqual(reads,[3,2,1]);
});

test('verified current general and DSNS posts are available while the November base is still loading',async t=>{
  drive.clearSession();
  const when=new Date(Date.now()-60000).toISOString();
  const recent=[{...item('fresh-dsns'),origin:'dsns',published_at:when},
    {...item('fresh-general'),origin:'general',published_at:when}];
  const bytes=JSON.stringify({previous:null,items:recent,updated_at:when});
  const head={first:1,last:2,id:'fixturePage99',sha:sha(bytes)};
  let networkPages=0;
  t.mock.method(globalThis,'fetch',async url=>{
    const {pathname}=new URL(url);
    if(pathname==='/api/auth/login')return Response.json({authenticated:true,username:'Franchuk',session_token:'fixture-session',expires_in:3600});
    if(pathname==='/api/auth/logout') return Response.json({authenticated:false});
    if(pathname==='/api/drive/named/live-feed.json')return Response.json({file:{id:'fixtureHead01'}});
    if(pathname==='/api/drive/file/fixtureHead01/media')return Response.json(head);
    if(pathname==='/api/drive/file/fixturePage99/media'){networkPages++;return new Response(bytes);}
    assert.fail(pathname);
  });
  await drive.passwordSignIn('fixture','fixture');
  let releaseBase,early;
  const compact=new Promise(resolve=>{releaseBase=resolve;});
  const preview=new Promise(resolve=>{early=resolve;});
  const full=drive.readArchive(compact,null,early);
  let completed=false;
  void full.then(()=>{completed=true;});
  try{
    const shown=await preview;
    assert.deepEqual(shown.map(p=>p.id),['fresh-dsns','fresh-general']);
    assert.equal(completed,false);
  }finally{
    releaseBase({items:[{...item('old'),origin:'dsns',published_at:'2026-11-05T10:00:00Z'}],packages:[]});
  }
  const final=await full;
  assert.deepEqual(final.items.map(p=>p.id),['old','fresh-dsns','fresh-general']);
  assert.equal(networkPages,1);
});

test('recent feed verifies bounded date-partitioned exact bytes and rejects corruption',async()=>{
  const now=Date.UTC(2026,11,4,12);
  const fresh={...item('fixture-fresh'),origin:'general',published_at:new Date(now-60000).toISOString()};
  const backfill={...fresh,id:'fixture-historical',published_at:new Date(now-86400001).toISOString()};
  const envelope=rows=>{
    const payload=JSON.stringify({general:rows,dsns:[]});
    return {schema:1,head:first.page,generated_at:new Date(now).toISOString(),payload,sha256:sha(payload)};
  };
  assert.deepEqual((await drive.verifyRecentFeed(envelope([fresh,backfill]),now)).items,[fresh,backfill]);
  await assert.rejects(drive.verifyRecentFeed({...envelope([fresh]),payload:envelope([]).payload},now),/контрольна сума/);
  await assert.rejects(drive.verifyRecentFeed(envelope([{...fresh,origin:'dsns'}]),now),/запис/);
  await assert.rejects(drive.verifyRecentFeed(envelope([{...fresh,published_at_precision:'estimated'}]),now),/запис/);
  await assert.rejects(drive.verifyRecentFeed(envelope([backfill,fresh]),now),/запис/);
  await assert.rejects(drive.verifyRecentFeed(envelope([fresh,fresh]),now));
  assert.equal((await drive.verifyRecentFeed(envelope(Array.from({length:150},(_,i)=>({...fresh,id:'recent-'+i}))),now)).items.length,150);
  await assert.rejects(drive.verifyRecentFeed(envelope([{...fresh,published_at:'2026-12-04'}]),now),/запис/);
  await assert.rejects(drive.verifyRecentFeed(envelope([{...fresh,published_at_precision:'approximate'}]),now),/запис/);
  await assert.rejects(drive.verifyRecentFeed(envelope(Array.from({length:151},(_,i)=>({...fresh,id:String(i)}))),now),/сторінка/);
});
test('password recent feed uses fast fixed endpoint and only 404 falls back to named Drive read',async t=>{
  drive.clearSession();
  let status=200;
  const calls=[];
  const payload=JSON.stringify({general:[],dsns:[]});
  const envelope={schema:1,head:null,generated_at:new Date().toISOString(),payload,sha256:sha(payload)};
  t.mock.method(globalThis,'fetch',async url=>{
    const {pathname}=new URL(url);calls.push(pathname);
    if(pathname==='/api/auth/login')return Response.json({authenticated:true,username:'fixture',session_token:'fixture',expires_in:3600});
    if(pathname==='/api/auth/logout')return Response.json({authenticated:false});
    if(pathname==='/api/drive/recent-feed')return status===200?Response.json(envelope):Response.json({error:'fixture'},{status});
    if(pathname==='/api/drive/named/recent-feed.json')return Response.json({file:{id:'recentFixture01'}});
    if(pathname==='/api/drive/file/recentFixture01/media')return Response.json(envelope);
    assert.fail(pathname);
  });
  await drive.passwordSignIn('fixture','fixture');
  assert.equal((await drive.readRecentFeed()).sha,envelope.sha256);
  assert.deepEqual(calls.slice(1),['/api/drive/recent-feed']);
  status=404;calls.length=0;
  assert.equal((await drive.readRecentFeed()).sha,envelope.sha256);
  assert.deepEqual(calls,['/api/drive/recent-feed','/api/drive/named/recent-feed.json','/api/drive/file/recentFixture01/media']);
  status=403;calls.length=0;
  await assert.rejects(drive.readRecentFeed(),{status:403});
  assert.deepEqual(calls,['/api/drive/recent-feed']);
});
