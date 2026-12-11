import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {startupPlatformRows} from './journal.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const lanes=['facebook','instagram','threads','tiktok','youtube','x','vk','ok','mailru','max','rutube','yandex'];
globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{authBaseUrl:'https://auth.fixture.invalid'}};
globalThis.location={protocol:'https:',hostname:'fixture.invalid'};
const drive=await import('./drive.mjs');

test('verified journal yields scoped cursors before held archive; global prefix remains exact',async t=>{
  const now=Date.now();
  const post=(id,platform,millis,extra={})=>({id,platform,origin:'general',text:id,
    source_id:'src',url:'https://example.com/'+id,files:[],published_at:new Date(now-millis).toISOString(),...extra});
  const prefix=Array.from({length:150},(_,i)=>post('telegram-'+i,'telegram',1000+i));
  const minorities=lanes.map((p,i)=>post(p+'-0',p,400000+i));
  const ok=Array.from({length:54},(_,i)=>post('ok-'+(i+1),'ok',410000+i));
  const items=[...prefix,...minorities,...ok,post('reddit-0','reddit',500000),
    post('approx','facebook',400001,{published_at_precision:'approximate'}),
    post('tz-missing','mailru',400000,{published_at:'2026-12-05T08:00:00'}),
    post('future','mailru',-3000)];
  const bytes=JSON.stringify({items,previous:null});
  const head={first:1,last:items.length,id:'fixturePage01',sha:sha(bytes)};
  const payload=JSON.stringify({general:prefix,dsns:[]});
  const envelope={schema:1,head,payload,sha256:sha(payload),generated_at:new Date(now).toISOString()};
  const reads=[];
  t.mock.method(globalThis,'fetch',async url=>{
    const {pathname}=new URL(url);
    reads.push(pathname);
    if(pathname==='/api/auth/login')return Response.json({authenticated:true,username:'fixture',session_token:'fixture',expires_in:3600});
    if(pathname==='/api/drive/recent-feed')return Response.json(envelope);
    if(pathname==='/api/drive/named/live-feed.json')return Response.json({file:{id:'fixtureHead01'}});
    if(pathname==='/api/drive/file/fixtureHead01/media')return Response.json(head);
    if(pathname==='/api/drive/file/fixturePage01/media')return new Response(bytes);
    assert.fail(pathname);
  });
  await drive.passwordSignIn('fixture','fixture');
  const index=await drive.readRecentFeed();
  assert.deepEqual(index.envelope,envelope);
  assert.equal(index.items.length,150);
  let resolveBase;
  const base=new Promise(r=>resolveBase=r);
  let archiveDone=false;
  let notify;
  const ready=new Promise(r=>notify=r);
  const archive=drive.readArchive(base,null,(posts,journalHead,perPlatform)=>notify({posts,journalHead,perPlatform}))
    .finally(()=>archiveDone=true);
  try{
    const {posts,journalHead,perPlatform}=await ready;
    assert.equal(archiveDone,false);
    assert.deepEqual(journalHead,head);
    assert.deepEqual(posts.map(p=>p.id),prefix.slice(0,100).map(p=>p.id));
    assert.equal(perPlatform.has('reddit'),false);
    const query=(items,platform='',cursor='')=>JSON.parse(createWorkspaceData({items,packages:[]})(
      '/api/posts?pagination=cursor&origin=general&limit=50'+(platform?'&platform='+platform:'')+
      (cursor?'&cursor='+encodeURIComponent(cursor):''))).body;
    const global=query(index.items);
    assert.deepEqual(global.posts.map(p=>p.id),prefix.slice(0,50).map(p=>p.id));
    assert.deepEqual(query(index.items,'',global.nextCursor).posts.map(p=>p.id),prefix.slice(50,100).map(p=>p.id));
    for(const platform of lanes){
      const scoped=startupPlatformRows(index.items,perPlatform.get(platform),platform);
      assert.equal(query(scoped,platform).posts[0]?.id,platform+'-0');
      assert.equal(scoped.length,platform==='ok'?50:1);
    }
    assert.deepEqual(reads,['/api/auth/login','/api/drive/recent-feed','/api/drive/named/live-feed.json',
      '/api/drive/file/fixtureHead01/media','/api/drive/file/fixturePage01/media']);
  }finally{
    resolveBase({items:[],packages:[]});
    await archive;
    drive.clearSession();
  }
});

test('scoped preview prefers compact versions and removes rows moved elsewhere',()=>{
  const supplements=[{id:'same',platform:'ok',text:'old'},{id:'moved',platform:'ok'},{id:'unique',platform:'ok'}];
  const index=[{id:'same',platform:'ok',text:'new'},{id:'moved',platform:'facebook'}];
  assert.deepEqual(startupPlatformRows(index,supplements,'ok'),[supplements[2],index[0]]);
});
