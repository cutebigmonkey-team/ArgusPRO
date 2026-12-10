import test from 'node:test';
import assert from 'node:assert/strict';
import {createWorkspaceData} from './workspace-data.mjs';

test('confirmed submission survives a new session and appears before the first post',async()=>{
  const folderId='folder_ident_12345';
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId,clientId:'abc.apps.googleusercontent.com'}};
  globalThis.location=new URL('https://argus.example.org');
  window.google=globalThis.google={accounts:{oauth2:{hasGrantedAllScopes:()=>true,
    initTokenClient:options=>({requestAccessToken:()=>options.callback({access_token:'test',expires_in:3600})})}}};
  const {signIn,clearSession,readSources,submitSource}=await import('./drive.mjs');
  const files=[];
  globalThis.fetch=async (url,options)=>{
    const u=new URL(url);
    if(u.pathname.endsWith('/about')) return Response.json({user:{permissionId:'same-person'}});
    if(options.method==='POST') {
      const file={...JSON.parse(options.body),id:'file_ident_12345'+files.length,createdTime:'2026-01-01'};
      files.push(file); return Response.json(file);
    }
    return Response.json({files:u.searchParams.get('q').includes('argus-site-source')?files:[]});
  };
  await signIn();
  const row=await submitSource('Канал','https://t.me/s/My_Channel','','general',[]);
  clearSession(); await signIn();
  const rows=await readSources();
  assert.equal(rows[0].id,row.id);
  const reply=JSON.parse(createWorkspaceData({items:[]},null,rows)('/api/sources'));
  assert.equal(reply.body.sources[0].postCountTotal,0);
  assert.equal(reply.body.sources[0].name,'Канал');
  await assert.rejects(submitSource('Дубль','https://t.me/MY_CHANNEL','','general',rows),/вже є/);
  assert.equal(files.length,1);
  const max=await submitSource('Канал MAX','https://www.max.ru/City_News-1/?utm_source=ref','','general',rows);
  assert.equal(max.platform,'max');
  assert.equal(max.url,'https://max.ru/City_News-1');
  const rutube=await submitSource('Канал RuTube','https://rutube.ru/channel/12345/','','general',[...rows,max]);
  assert.equal(rutube.platform,'rutube');
  clearSession();await signIn();
  const persisted=await readSources();
  assert.deepEqual(persisted.map(s=>s.platform),['telegram','max','rutube']);
  const api=createWorkspaceData({items:[]},null,persisted);
  for(const path of ['/api/platforms','/fixtures/platforms.json','/fixtures/regions.json']){
    const labels=JSON.parse(api(path)).body.platforms.filter(p=>p.id==='max'||p.id==='rutube');
    assert.deepEqual(labels,[{id:'max',label:'MAX'},{id:'rutube',label:'RuTube'}]);
  }
  await assert.rejects(submitSource('Дубль','https://max.ru/city_news-1','','general',persisted),/вже є/);
  assert.equal(files.length,3);
  clearSession();
});

test('MAX only accepts public channel addresses, never private invites, bots or a post as a channel',async()=>{
  globalThis.window??={};
  const {sourceAddress}=await import('./drive.mjs');
  for(const address of ['https://max.ru/','https://max.ru/share','https://max.ru/JOIN','https://max.ru/owner_bot',
    'https://max.ru/join/private','https://max.ru/channelName/AbCD0123-xy','https://max.ru/News?ref=invite',
    'https://max.ru/News#login','https://max.ru/News?token=private','https://web.max.ru/News',
    'https://user@max.ru/News','https://max.ru/'+('x'.repeat(65))])assert.throws(()=>sourceAddress(address),Error,address);
  assert.throws(()=>sourceAddress('https://whatsapp.com/channel/1234'));
});

test('MAX is selectable before source sync and receives real archive rows only once',()=>{
  const get=(api,path)=>JSON.parse(api(path)).body;
  const preview=createWorkspaceData({items:[]},null,[]);
  const path='/api/posts?pagination=cursor&origin=general&platform=max&limit=50';
  assert.deepEqual(get(preview,'/api/platforms').platforms.filter(p=>p.id==='max'),[{id:'max',label:'MAX'}]);
  assert.deepEqual(get(preview,path).posts,[]);
  assert.deepEqual(get(preview,'/api/sources').sources,[]);
  const channel={id:'channel',name:'Desk',platform:'max',url:'https://max.ru/Desk',origin:'general'};
  const row={id:'max:desk/AbCd_01-XyZ',platform:'max',source_id:channel.id,origin:'general',
    text:'Verified public item',published_at:'2026-12-09T11:45:00Z',url:channel.url+'/AbCd_01-XyZ'};
  const live=createWorkspaceData({items:[row,row]},null,[channel]);
  assert.deepEqual(get(live,'/api/platforms').platforms.filter(p=>p.id==='max'),[{id:'max',label:'MAX'}]);
  assert.deepEqual(get(live,path).posts.map(p=>p.id),[row.id]);
  assert.deepEqual(get(live,path.replace('platform=max','platform=rutube')).posts,[]);
});
