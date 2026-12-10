import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {createWorkspaceData} from './workspace-data.mjs';
import {officialSocialRows,startupPlatformRows} from './journal.mjs';

const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{authBaseUrl:'https://auth.fixture.invalid'}};
globalThis.location={protocol:'https:',hostname:'fixture.invalid'};
const drive=await import('./drive.mjs');
const now=Date.now();
const post=(id,platform,delay,extra={})=>({id,platform,origin:'general',text:id,
  source_id:'src',url:'https://example.com/'+id,files:[],published_at:new Date(now-delay).toISOString(),...extra});
const global=Array.from({length:630},(_,i)=>post('telegram-'+i,'telegram',1000+i));
const ok=Array.from({length:15},(_,i)=>post('ok-'+i,'ok',400000+i));
const head={first:1,last:500,id:'fixtureHead01',sha:'b'.repeat(64)};
const build=parts=>{
  const payload=JSON.stringify({general:global,dsns:[],byPlatform:{ok:{general:ok,dsns:[]}},...parts});
  return {schema:1,head,generated_at:new Date(now).toISOString(),payload,sha256:sha(payload)};
};

test('read private HOT preview via existing auth, with bounded read; unfiltered full cursor, separate minority lane',async t=>{
  const envelope=build();
  const calls=[];
  t.mock.method(globalThis,'fetch',async (url,options)=>{
    const {pathname,searchParams}=new URL(url);
    calls.push(pathname);
    assert.equal(options.cache,'no-store');
    if(pathname==='/api/auth/login')return Response.json({authenticated:true,username:'fixture',session_token:'fixture',expires_in:3600});
    if(pathname==='/api/drive/named/hot-feed.json')return Response.json({file:{id:'fixtureHot01',version:'123'}});
    if(pathname==='/api/drive/file/fixtureHot01/media'){
      assert.equal(searchParams.get('limit'),String(4*1024*1024));
      return Response.json(envelope);
    }
    assert.fail(pathname);
  });
  await drive.passwordSignIn('fixture','fixture');
  try{
    const hot=await drive.readHotFeed();
    assert.equal(await drive.readHotFeed(),hot);
    assert.deepEqual(hot.head,head);
    const query=(items,platform='')=>{
      const read=createWorkspaceData({items,packages:[]});
      return cursor=>JSON.parse(read('/api/posts?pagination=cursor&origin=general&limit=50'+
        (platform?'&platform='+platform:'')+(cursor?'&cursor='+encodeURIComponent(cursor):''))).body;
    };
    const page=query(hot.items);
    const got=[];
    let cursor;
    do{const next=page(cursor);got.push(...next.posts.map(p=>p.id));cursor=next.nextCursor;}while(cursor);
    assert.deepEqual(got,global.map(p=>p.id));
    // Browser may have already paged through all 150 compact-index records.
    // Its exact cursor anchor remains honored when the HOT prefix takes over.
    const compactPage=query(hot.items.slice(0,149));
    const c1=compactPage(),c2=compactPage(c1.nextCursor);
    assert.deepEqual(page(c2.nextCursor).posts.map(p=>p.id),global.slice(100,150).map(p=>p.id));
    assert.deepEqual(query(startupPlatformRows(hot.items,hot.byPlatform.get('ok'),'ok'),'ok')().posts.map(p=>p.id),ok.map(p=>p.id));
    assert.deepEqual(calls,['/api/auth/login','/api/drive/named/hot-feed.json','/api/drive/file/fixtureHot01/media',
      '/api/drive/named/hot-feed.json']);
    drive.clearSession();
    await drive.passwordSignIn('fixture','fixture');
    assert.notEqual(await drive.readHotFeed(),hot);
    assert.equal(calls.filter(path=>path==='/api/drive/file/fixtureHot01/media').length,2);
  }finally{drive.clearSession();}
});

test('HOT bytes reject checksum, false origin, false platform, duplicate, date, count and lane changes',async()=>{
  const rejects=[
    {...build(),sha256:'f'.repeat(64)},
    build({byPlatform:{reddit:{general:ok}}}),
    build({byPlatform:{ok:{dsns:ok}}}),
    build({byPlatform:{ok:{general:[global[0]]}}}),
    build({byPlatform:{ok:{general:[ok[0],ok[0]]}}}),
    build({byPlatform:{ok:{general:[{...ok[0],published_at_precision:'estimated'}]}}}),
    build({byPlatform:{ok:{general:[{...ok[0],published_at:'2026-12-05'}]}}}),
    build({byPlatform:{ok:{general:ok.toReversed()}}}),
    build({byPlatform:{ok:{general:[...ok,post('ok-extra','ok',800000)]}}}),
  ];
  for(const envelope of rejects)await assert.rejects(drive.verifyHotFeed(envelope,now));
});

test('optional HOT request runs only after compact reveal and never touches a Reddit filter',()=>{
  const workspace=readFileSync(new URL('./workspace.mjs',import.meta.url),'utf8');
  const reveal=workspace.indexOf("publishStartupFeed(index.items,current,'index',index.head);");
  assert.ok(reveal>0&&workspace.indexOf('requestHotStartupFeed(current,index.head);')>reveal);
  assert.ok(workspace.includes("platform==='reddit')return null;"));
  assert.ok(workspace.includes("scope==='all'&&hot.length<compact.length"));;
  assert.ok(workspace.includes('key!==hotHeadKey(feed.head)'));
});

test('All posts pages include official social lane entries exactly once with the original attribution',async()=>{
  const targets=['facebook','instagram','x','tiktok','vk','max','rutube'];
  const makeOfficial=(platform,i)=>post('official-'+platform,platform,2000+i,{origin:'dsns'});
  const rows=targets.map(makeOfficial);
  const other=makeOfficial('ok',9);
  const byPlatform=Object.fromEntries([...rows,other].map(row=>[row.platform,{dsns:[row]}]));
  const hot=await drive.verifyHotFeed(build({general:[global[0]],byPlatform}),now);
  const journal=new Map([['facebook',[{...rows[0],text:'earlier revision'}]]]);
  const compact={...rows[0],text:'compact revision'};
  const api=createWorkspaceData({items:[...officialSocialRows(journal,hot.byPlatform),...hot.items,compact]});
  const query=(origin,extra='')=>JSON.parse(api('/api/posts?pagination=cursor&limit=2&origin='+origin+extra)).body;
  const collected=[];
  let page=query('all');
  while(true){
    collected.push(...page.posts);
    if(!page.nextCursor)break;
    page=query('all','&cursor='+encodeURIComponent(page.nextCursor));
  }
  assert.deepEqual(collected.map(row=>row.id),[global[0].id,...rows.map(row=>row.id)]);
  assert.equal(collected[1].text,compact.text);
  for(const row of rows){
    const filtered=query('all','&platform='+row.platform);
    assert.deepEqual(filtered.posts.map(p=>[p.id,p.origin]),[[row.id,'dsns']]);
    assert.equal(query('dsns','&platform='+row.platform).posts[0].id,row.id);
  }
});
