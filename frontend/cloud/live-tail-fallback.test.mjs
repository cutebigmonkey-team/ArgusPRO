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
