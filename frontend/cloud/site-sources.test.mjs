import test from 'node:test';
import assert from 'node:assert/strict';
import {createWorkspaceData} from './workspace-data.mjs';
import {filterItems,platformLabel,summarize} from './catalog.mjs';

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
  const yandex=await submitSource('Дзен · Канал','https://zen.yandex.ru/City_News/?utm_source=site','','general',[...rows,max,rutube]);
  assert.equal(yandex.platform,'yandex');
  assert.equal(yandex.url,'https://dzen.ru/city_news');
  clearSession();await signIn();
  const persisted=await readSources();
  assert.deepEqual(persisted.map(s=>s.platform),['telegram','max','rutube','yandex']);
  const api=createWorkspaceData({items:[]},null,persisted);
  for(const path of ['/api/platforms','/fixtures/platforms.json','/fixtures/regions.json']){
    const labels=JSON.parse(api(path)).body.platforms.filter(p=>p.id==='max'||p.id==='rutube');
    assert.deepEqual(labels,[{id:'max',label:'MAX'},{id:'rutube',label:'RuTube'}]);
  }
  await assert.rejects(submitSource('Дубль','https://max.ru/city_news-1','','general',persisted),/вже є/);
  await assert.rejects(submitSource('Дубль','https://www.dzen.ru/CITY_NEWS','','general',persisted),/вже є/);
  assert.equal(files.length,4);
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

test('Yandex accepts Dzen publishers, IDs and rubrics, and rejects company news',async()=>{
  globalThis.window??={};
  const {sourceAddress}=await import('./drive.mjs');
  for(const key of ['dzen.ru/city-news.1','dzen.ru/id/0123456789abcdef01234567',
                     'dzen.ru/news/rubric/science']){
    assert.deepEqual(sourceAddress('https://www.'+key+'/?yclid=123'),{platform:'yandex',url:'https://'+key,key});
  }
  for(const address of ['https://yandex.ru/','https://yandex.ru/company/news','https://www.yandex.ru/company/news/?yclid=123',
      'https://yandex.ru/company/news/a','https://dzen.ru/search',
      'https://dzen.ru/PROFILE','https://dzen.ru/login','https://dzen.ru/id/0123','https://dzen.ru/news/rubric/',
      'https://dzen.ru/news/story/record','https://zen.yandex.ru/media/channel/article','https://dzen.ru/a/post',
      'https://example@dzen.ru/desk','http://dzen.ru/desk','https://dzen.ru/desk#invite','https://dzen.ru/desk?ref=private',
      'https://dzen.ru/desk?token=private','https://m.dzen.ru/desk','https://dzen.ru/'+('x'.repeat(81))])
    assert.throws(()=>sourceAddress(address),Error,address);
  assert.equal(sourceAddress('https://dzen.ru.example.com/desk').platform,'rss');
});

test('Yandex starts empty, then verified posts reach All posts, a separate source, archive and analytics',()=>{
  const get=(api,path)=>JSON.parse(api(path)).body;
  const preview=createWorkspaceData({items:[]});
  for(const path of ['/api/platforms','/fixtures/platforms.json','/fixtures/regions.json']){
    const labels=get(preview,path).platforms.filter(p=>['vk','x','instagram','facebook','yandex'].includes(p.id));
    assert.deepEqual(labels.map(p=>p.label),['Facebook','Instagram','VK','X','Yandex']);
  }
  const path='/api/posts?pagination=cursor&origin=all&limit=50';
  assert.deepEqual(get(preview,path+'&platform=yandex').posts,[]);
  assert.deepEqual(get(preview,'/api/sources').sources,[]);
  const channel={id:'press',name:'Дзен · Редакція',url:'https://dzen.ru/press',platform:'yandex',origin:'general'};
  const yandex={id:'yandex:publisher-item',platform:'yandex',origin:'general',source_id:channel.id,files:[],
    text:'Оновлення редакції',published_at:'2026-12-10T09:40:00Z',url:'https://dzen.ru/a/press-item'};
  const rss={...yandex,id:'rss:other',source_id:'another',url:'https://example.com/post',platform:'rss',published_at:'2026-12-10T09:41:00Z'};
  const items=[yandex,rss];
  const api=createWorkspaceData({items:[...items,yandex]},null,[channel]);
  assert.deepEqual(get(api,path).posts.map(p=>p.id),[rss.id,yandex.id]);
  assert.deepEqual(get(api,path+'&platform=yandex').posts.map(p=>p.sourceName),[channel.name]);
  assert.deepEqual(get(api,path+'&platform=yandex').posts.map(p=>p.url),[yandex.url]);
  assert.deepEqual(get(api,path.replace('origin=all','origin=dsns')).posts,[]);
  assert.equal(get(api,'/api/sources').sources.find(s=>s.platform==='yandex').postCountTotal,1);
  assert.deepEqual(get(api,'/api/analytics/summary?platform=yandex').platformBreakdown,[{platform:'yandex',count:1}]);
  assert.equal(platformLabel('yandex'),'Yandex');
  assert.equal(summarize(filterItems(items,'ОНОВЛЕННЯ','yandex')).posts,1);
});

test('old newsroom rows and source are excluded without changing archived data or other publishers',()=>{
  const base={platform:'yandex',origin:'general',files:[],text:'Yandex https://yandex.ru/company/news',
    published_at:'2026-12-10T09:40:00Z'};
  const retired={platform:'yandex',id:'public-yandex-a9a0c9a1cb73333c21',url:'https://yandex.ru/company/news'};
  const items=[
    {...base,id:'mode',capture_mode:'yandex_newsroom'},
    {...base,id:'source',source_id:retired.id},
    {...base,id:'address',source_url:retired.url},
    {...base,id:'post',post_url:retired.url+'/story'},
    {...base,id:'url',url:'https://www.yandex.ru/company/news/old?utm_source=test'},
    {...base,id:'dzen',url:'https://dzen.ru/a/abc123',capture_mode:'dzen_public',source_id:'other'},
    {...base,id:'rss',url:retired.url,platform:'rss'},
  ];
  const saved=structuredClone(items);
  const api=createWorkspaceData({items},null,[retired]);
  const get=path=>JSON.parse(api(path)).body;
  assert.deepEqual(get('/api/posts?origin=general').posts.map(p=>p.id),['dzen','rss']);
  assert.deepEqual(get('/api/posts?origin=all&platform=yandex&pagination=cursor').posts.map(p=>p.id),['dzen']);
  assert.equal(get('/api/analytics/summary?platform=yandex').totalPosts,1);
  assert.deepEqual(get('/api/sources').sources.filter(s=>s.platform==='yandex').map(s=>s.id),['yandex:other']);
  assert.deepEqual(filterItems(items,'','yandex').map(p=>p.id),['dzen']);
  assert.deepEqual(items,saved);
});
