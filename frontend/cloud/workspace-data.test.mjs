import test from 'node:test';
import assert from 'node:assert/strict';
import {createWorkspaceData, originalCommentUrl, originalPostUrl, toPost} from './workspace-data.mjs';
import {postDetails, readerJournalRow} from './post-reader.mjs';
const item = (id, extra={}) => ({id, origin:'general', platform:'telegram', text:'Матеріал', url:'https://t.me/channel/1', source_name:'Джерело', published_at:'2026-10-30T12:00:00Z', observed_at:'2026-10-30T13:00:00Z', files:[], ...extra});
const read = (response, path) => JSON.parse(response(path));

test('reader expands the exact verified post and retains verified zero counters',()=>{
  const data=item('id',{platform:'instagram',text:'Початок',text_may_be_truncated:true,url:''});
  const preview=toPost(data);
  assert.equal(preview.textMayBeTruncated,true);
  const full={...data,text:'Початок\nЗавершення',text_may_be_truncated:false,likes:0,
    files:[{name:'photo.jpg'}],url:'https://www.instagram.com/p/123/'};
  const other=[{...full,platform:'x'},{...full,id:'different'},{...full,sample:true}];
  assert.equal(postDetails(preview,other).text,'');
  assert.equal(postDetails(preview,other).url,'');
  const result=postDetails(preview,[...other,full]);
  assert.equal(result.text,full.text);
  assert.equal(result.textMayBeTruncated,false);
  assert.equal(result.url,full.url);
  assert.equal(result.likesKnown,true);
  assert.equal(result.likes,0);
  assert.equal(result.viewsKnown,false);
  assert.deepEqual(result.files,full.files);
  assert.equal(preview.text,'Початок');
});

test('reader excludes metadata, search snippets and longer fragments on every platform',()=>{
  for(const platform of ['facebook','instagram','x','vk','max','ok','rss','telegram','youtube','threads','tiktok','rutube','mailru','yandex']){
    for(const partial of [{capture_mode:'search_preview'},{capture_mode:'public_article_excerpt'},{processing_status:'metadata_only'},{text_may_be_truncated:true}]){
      const url=({facebook:'https://www.facebook.com/desk/posts/123',
        instagram:'https://www.instagram.com/p/abc/',x:'https://x.com/desk/status/123'})[platform]||'https://t.me/channel/1';
      const raw=item('chosen',{platform,url,...partial,title:'Preview',text:'x'.repeat(999)});
      const preview=toPost(raw);
      const result=postDetails(preview,[{...raw,text:'x'.repeat(2400)}]);
      assert.equal(result.text,'');
      assert.equal(result.title,'');
      assert.equal(result.textMayBeTruncated,true);
      assert.equal(result.url,raw.url);
      const whole=item('chosen',{platform,text:'Complete',text_may_be_truncated:false});
      assert.equal(postDetails(preview,[whole]).text,whole.text);
      assert.equal(postDetails(toPost(whole),[raw]).text,whole.text);
    }
  }
});

test('reader finds the selected full post before archive completion, even under a compact projection',()=>{
  const raw=item('target',{platform:'max',text:'x'.repeat(999),text_may_be_truncated:true});
  const preview=toPost(raw);
  const full={...raw,text:raw.text+' '+('довгий текст '.repeat(1000))+'кінець',text_may_be_truncated:false};
  const platforms=new Map([['max',[full]]]);
  const tail={entries:[{row:{...full,id:'wrong'}},{row:{...full,platform:'x'}},{row:full}]};
  for(const state of [{platforms},{tail},{lookup:id=>id===raw.id?full:undefined},{lookup:()=>({...full,sample:true}),tail}]){
    const row=readerJournalRow(preview,state);
    assert.equal(row,full);
    assert.equal(postDetails(postDetails(preview,[raw]),[row]).text,full.text);
  }
  assert.equal(readerJournalRow(preview,{lookup:()=>({...full,platform:'x'})}),undefined);
});

test('full bodies from verified feed payloads stay out of the card and survive competing excerpts',()=>{
  for(const platform of ['max','telegram','rss','facebook','instagram','x','vk','youtube','threads','tiktok','ok','mailru','rutube']){
    const raw=Object.freeze(item('target',{platform,text:'я'.repeat(999)+'🚒',text_may_be_truncated:true}));
    const full=raw.text+'\n\n'+'Довгий допис. '.repeat(900)+'\nОстанній рядок.';
    const saved=Object.freeze({...raw,full_text:full});
    const preview=toPost(saved);
    assert.equal(preview.text,raw.text);
    assert.equal(preview.full_text,undefined);
    const journal={...raw,text:full,text_may_be_truncated:null};
    for(const where of [
      {feed:[saved]}, {recent:[journal]}, {tail:{entries:[{row:journal}]}},
      {hot:{items:[saved]}}, {hot:{byPlatform:new Map([[platform,[saved]]])}},
      {lanes:{peek:p=>p===platform?{items:[saved]}:null}},
      {platforms:new Map([[platform,[journal]]])}
    ]){
      const row=readerJournalRow(preview,{lookup:()=>raw,tail:{entries:[{row:raw}]},...where});
      const result=postDetails(preview,[row]);
      assert.equal(result.text,full);
      assert.equal(result.textMayBeTruncated,false);
    }
    for(const change of [{id:'other'},{platform:'other'},{sample:true},{capture_mode:'search_preview'},
      {processing_status:'metadata_only'},{full_text:'інший текст'.repeat(500)},{full_text:raw.text},{full_text:42}]){
      assert.equal(postDetails(preview,[{...saved,...change}]).text,'');
    }
  }
});

test('lagging copies only complete a compatible edition and never restore outdated metrics',()=>{
  const latest=item('edited',{platform:'max',text:'Новий початок…',text_may_be_truncated:true,views:25,likes:0});
  const preview=toPost(latest);
  const obsolete={...latest,text:'Попередній текст',text_may_be_truncated:false,views:2,likes:3};
  const compatible={...obsolete,text:'Новий початок і останній абзац.'};
  const lanes={peek:()=>({items:[obsolete]})};
  for(const state of [{lookup:()=>latest},{feed:[latest]},{tail:{entries:[{row:latest}]}}]){
    const missing=readerJournalRow(preview,{...state,lanes});
    assert.equal(missing,latest);
    assert.equal(postDetails(preview,[missing]).text,'');
    const withBody={...state,hot:{items:[obsolete]},lanes:{peek:()=>({items:[compatible]})}};
    const result=readerJournalRow(preview,withBody);
    assert.equal(result.text,compatible.text);
    assert.equal(result.views,25);
    assert.equal(result.likes,0);
    assert.equal(readerJournalRow(preview,withBody),result);
  }
});

test('reader works without a URL, hides search snippets and rejects unsafe original links',()=>{
  const original=toPost(item('id',{capture_mode:'search_preview'}));
  assert.match(original.text,/пошукове прев/);
  assert.equal(postDetails(original,[]).text,'');
  for(const url of ['javascript:alert(1)','https://user:pass@example.org/','data:text/html,unsafe','']){
    assert.equal(postDetails({...original,url},[]).url,'');
  }
});

test('saved personal feed keyword filters feeds without hiding archive analytics',()=>{
  const snapshot={items:[item('match',{text:'ПОВІНЬ у громаді'}),item('other',{text:'Інша новина'})]};
  const response=createWorkspaceData(snapshot,null,[],null,{feedKeyword:'повінь'});
  assert.deepEqual(read(response,'/api/posts').body.posts.map(p=>p.id),['match']);
  assert.equal(read(response,'/api/analytics/summary').body.totalPosts,2);
});

test('post counters distinguish missing values from real zero and preserve shares',()=>{
  const unknown=toPost(item('missing'));
  assert.equal(unknown.likesKnown,false);assert.equal(unknown.viewsKnown,false);assert.equal(unknown.commentsKnown,false);assert.equal(unknown.sharesKnown,false);
  const real=toPost(item('real',{engagement:{likes:0,views:123,comments:2,shareCount:4}}));
  assert.deepEqual([real.likes,real.views,real.commentsCount,real.shares],[0,123,2,4]);
  assert(real.likesKnown&&real.viewsKnown&&real.commentsKnown&&real.sharesKnown);
});
test('the real DSNS Air Alert post is in the Kyiv November 2 feed', () => {
  const url='https://t.me/dsns_telegram/79375';
  const post=item('telegram:dsns_telegram/79375',{url,origin:'dsns',published_at:'2026-11-01T22:00:03+00:00'});
  const response=createWorkspaceData({items:[post]});
  const from=Date.now; Date.now=()=>Date.parse('2026-11-02T12:00:00Z');
  try {
    const result=read(response,'/api/posts?origin=dsns&from=2026-11-02&to=2026-11-02');
    assert.equal(result.body.posts[0].publicationDay,'2026-11-02');
    assert.equal(result.body.posts[0].url,url);
    assert.equal(read(response,'/api/posts?origin=general').body.posts.length,0);
  } finally {Date.now=from;}
});
test('rediscovery does not promote an undated post or include it in a publication window', () => {
  const response = createWorkspaceData({items:[item('undated',{published_at:null,discovered_at:'2026-11-02T12:00:00Z'}),item('known')]});
  const ids = query => read(response,'/api/posts?'+query).body.posts.map(p=>p.id);
  assert.deepEqual(ids(''),['known','undated']);
  assert.deepEqual(ids('sort=discovered_at'),['undated','known']);
  assert.deepEqual(ids('from=2026-11-02'),[]);
});
test('real archive maps to the main feed; samples are excluded; all rows are searchable', () => {
  const response = createWorkspaceData({items:[...Array.from({length:1205}, (_,i)=>item(String(i))),item('sample',{sample:true})]});
  const result = read(response,'/api/posts?limit=1000&origin=general');
  assert.equal(result.status,200); assert.equal(result.body.posts.length,1205);
  assert.equal(read(response,'/api/analytics/summary').body.totalPosts,1205);
  assert.equal(read(response,'/api/sources').body.sources[0].postCountTotal,1205);
});
test('DSNS classification uses source identity, not news text, and filters dates and platforms', () => {
  const response = createWorkspaceData({items:[item('one',{source_name:'Обласне управління',origin:'dsns'}),item('two',{text:'ДСНС врятували людей',platform:'rss'}),item('three',{origin:'dsns',published_at:'2026-10-25T12:00:00Z'})]});
  assert.deepEqual(read(response,'/api/posts?origin=dsns').body.posts.map(p=>p.id),['one','three']);
  assert.equal(read(response,'/api/analytics/summary?origin=dsns&from=2026-10-29').body.totalPosts,1);
  assert.equal(read(response,'/api/analytics/summary?platform=rss').body.totalPosts,1);
});
test('untrusted links are blocked and partial capture remains visibly identified', () => {
  const p = toPost(item('x',{url:'javascript:alert(1)',capture_mode:'search_preview',source_match:'search_query_only',media_urls:['https://tracker.example/pixel']}));
  assert.equal(p.url,''); assert.equal(p.imageUrl,''); assert.match(p.text,/пошукове прев’ю/); assert.match(p.text,/Авторство не підтверджено/);
});
test('unknown functions fail explicitly and analytics do not invent sentiment', () => {
  const response = createWorkspaceData({items:[item('x')]});
  assert.equal(read(response,'/fixtures/ai-conversations.json').status,503);
  assert.deepEqual(read(response,'/api/analytics/summary').body.sentiment,{positive:0,neutral:0,negative:0});
});

test('general posts include unclassified sources while official posts and analytics keep their attribution', () => {
  const items = [
    item('unit-fb',{platform:'facebook',origin:'dsns',source_name:'Обухівське РУ'}),
    item('unit-tg',{origin:'dsns'}),
    item('unit-site',{platform:'rss',origin:'dsns'}),
    item('news',{platform:'rss',source_name:'Новини ДСНС',text:'ДСНС ліквідувала пожежу'}),
    item('repost',{text:'Перепублікація з каналу ДСНС'}),
    item('unverified',{origin:null,source_name:'ДСНС'}),
  ];
  const response=createWorkspaceData({items},{assessments:{news:{official_source:true}}});
  const ids = origin => read(response,'/api/posts?limit=1000&origin='+origin).body.posts.map(p=>p.id);
  assert.deepEqual(ids('dsns'),['unit-fb','unit-tg','unit-site']);
  assert.deepEqual(ids('general'),['news','repost','unverified']);
  assert.equal(read(response,'/api/analytics/summary?origin=general').body.totalPosts,2);
  assert.equal(toPost(items.at(-1)).origin,'unknown');
  assert.equal(read(response,'/api/analytics/summary').body.totalPosts,6);
});

test('repeated feed queries reuse one payload and a later sort does not replace it', () => {
  const response = createWorkspaceData({items:[item('a'), item('b', {published_at:'2026-11-01T12:00:00Z'})]});
  const first = response('/api/posts');
  assert.equal(response('/api/posts'), first);
  response('/api/posts?sort=discovered_at');
  assert.equal(response('/api/posts'), first);
});

test('DSNS resources, cursor pages and analytics use the same registry units',()=>{
  const ref=n=>({sheet:'ДСНС ресурси',cell:'C'+n});
  const registered=[
    {id:'hq-facebook',origin:'dsns',platform:'facebook',name:'ДСНС України',references:[ref(3)]},
    {id:'hq-insta',origin:'dsns',platform:'instagram',name:'ДСНС України',references:[ref(5)]},
    {id:'kyiv',origin:'dsns',platform:'rss',name:'Ресурс Київщини',references:[ref(9)]},
    {id:'west',origin:'dsns',platform:'facebook',name:'АРЗ СП',references:[ref(130)]},
    {id:'north',origin:'dsns',platform:'facebook',name:'АРЗ СП',references:[ref(179)]},
    {id:'added',origin:'dsns',platform:'rss',name:'Доданий підрозділ',references:[ref(376)]},
  ];
  const rows=registered.map(r=>item(r.id,{platform:r.platform,source_id:r.id,source_name:r.name,origin:r.origin,region:'Україна'}));
  rows.push(item('unregistered',{platform:'facebook',origin:'dsns',source_name:'АРЗ СП',region:'Україна'}));
  rows.push(item('news',{source_name:'ДСНС України',text:'ДСНС України',region:'Україна'}));
  const allKey=JSON.stringify(['dsns','','','']);
  const response=createWorkspaceData({items:rows},null,registered,{summaries:{[allKey]:{totalPosts:999,postsByDay:[]}}});
  const api=path=>read(response,path).body;
  const options=api('/fixtures/regions.json').dsnsUnits;
  assert.deepEqual(api('/api/dsns/units').dsnsUnits,options);
  assert.equal(options.length,173);
  assert(options.some(o=>o.name==='Обухівське РУ'));
  assert(!options.some(o=>o.name==='Україна'));
  const pair=options.filter(o=>o.name.startsWith('АРЗ СП · '));
  assert.equal(pair.length,2);
  assert.notEqual(pair[0].name,pair[1].name);
  const q='/api/posts?origin=dsns&unit=unit-2&pagination=cursor&limit=1';
  const first=api(q),next=api(q+'&cursor='+encodeURIComponent(first.nextCursor));
  assert.equal(first.totalMatched,2);
  assert.deepEqual(new Set([first.posts[0].id,next.posts[0].id]),new Set(['hq-insta','hq-facebook']));
  assert.equal(api(q.replace('unit-2','unit-9')+'&cursor='+encodeURIComponent(first.nextCursor)).error,'invalid_cursor');
  assert.deepEqual(api('/api/posts?origin=dsns&unit=unit-2&platform=instagram').posts.map(p=>p.id),['hq-insta']);
  assert.equal(api('/api/analytics/summary?origin=dsns&unit=unit-2').totalPosts,2);
  assert.equal(api('/api/analytics/summary?origin=dsns&unit=unit-2&platform=instagram').totalPosts,1);
  assert.equal(api('/api/analytics/summary?origin=dsns&unit=unit-2&from=2026-10-31').totalPosts,0);
  for(const [id,source] of [['unit-130','west'],['unit-179','north'],['unit-9','kyiv']]){
    assert.deepEqual(api('/api/posts?origin=dsns&unit='+id).posts.map(p=>p.id),[source]);
  }
  assert.equal(api('/api/analytics/summary?origin=general').totalPosts,1);
});

test('only canonical publication destinations survive in previews and archived originals',()=>{
  const fixtures=[
    ['instagram','https://instagram.com/desk/reel/BAb_32-1/?igsh=x#fragment','https://www.instagram.com/reel/BAb_32-1/'],
    ['instagram','https://www.instagram.com/p/ABC/?utm_source=profile','https://www.instagram.com/p/ABC/'],
    ['x','https://mobile.twitter.com/Desk/status/456/photo/1?s=20','https://x.com/Desk/status/456'],
    ['x','https://x.com/i/status/456#share','https://x.com/i/web/status/456'],
    ['facebook','https://m.facebook.com/newsdesk/posts/pfbidABC123?ref=feed','https://www.facebook.com/newsdesk/posts/pfbidABC123'],
    ['facebook','https://www.facebook.com/story.php?id=123&story_fbid=456&ref=feed','https://www.facebook.com/permalink.php?story_fbid=456&id=123'],
    ['facebook','https://facebook.com/groups/desk/permalink/456/','https://www.facebook.com/groups/desk/posts/456/'],
    ['facebook','https://facebook.com/photo.php?fbid=789&set=other','https://www.facebook.com/photo/?fbid=789'],
    ['rss','https://news.example/story?id=1','https://news.example/story?id=1']
  ];
  for(const [platform,url,expected] of fixtures){
    const row=item('test',{platform,url});
    const preview=toPost(row);
    assert.equal(preview.url,expected);
    assert.equal(postDetails({...preview,url},[]).url,expected);
    assert.equal(postDetails({...preview,url:''},[row]).url,expected);
    assert.equal(originalPostUrl(platform,expected),expected);
  }
});

test('profiles, account controls, off-platform URLs and ambiguous IDs never become social originals',()=>{
  const denied={
    x:['https://x.com/home','https://x.com/me/status/1','https://x.com/desk','https://x.com/i/flow/login',
       'https://x.com/intent/tweet','https://x.com/desk/status/42/redirect','https://twitter.com:8443/a/status/123'],
    instagram:['https://instagram.com/desk/','https://www.instagram.com/accounts/login/',
       'https://instagram.com/me/p/123/','https://l.instagram.com/','https://instagram.com/p/abc/extra',
       'https://user@example.org/p/123/','https://example.org/p/123/','https://instagram.com:444/p/abc/'],
    facebook:['https://www.facebook.com/me','https://facebook.com/profile.php?id=1','https://facebook.com/login',
       'https://facebook.com/me/posts/123','https://facebook.com/story.php?id=123&id=456&story_fbid=789',
       'https://facebook.com/l.php','https://facebook.com/share/p/abc']
  };
  for(const [platform,urls] of Object.entries(denied)){
    for(const url of [...urls,'https://example.org/reader','https://user:password@x.com/desk/status/42','',null]){
      const raw=item('test',{platform,url});
      assert.equal(toPost(raw).url,'');
      assert.equal(postDetails({...toPost(raw),url},[raw]).url,'');
    }
  }
});

test('public comment links keep only a validated comment identifier on the direct post',()=>{
  const fb='https://www.facebook.com/desk/posts/123';
  assert.equal(originalCommentUrl('facebook',fb+'?ref=feed&comment_id=456&reply_comment_id=789#share'),
    fb+'?comment_id=456&reply_comment_id=789');
  assert.equal(originalCommentUrl('facebook',fb+'?comment_id=abc'),'');
  assert.equal(originalCommentUrl('instagram','https://instagram.com/p/abc/c/123/?igsh=removed'),
    'https://www.instagram.com/p/abc/c/123/');
  assert.equal(originalCommentUrl('instagram','https://instagram.com/accounts/login/?comment_id=123'),'');
  assert.equal(originalCommentUrl('x','https://x.com/desk/status/123?s=42'),'https://x.com/desk/status/123');
});
