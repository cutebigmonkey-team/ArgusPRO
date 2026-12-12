import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createWorkspaceData} from './workspace-data.mjs';

const day='2026-02-12T08:00:00Z', old='2026-02-11T08:00:00Z';
const item=(id, options={})=>({id,origin:'general',platform:'rss',title:'перевірка запису',text:'текст',published_at:day,...options});
const model=(items,prefs={})=>createWorkspaceData({items},null,[],null,prefs);
const read=(respond,params={})=>JSON.parse(respond('/api/posts?'+new URLSearchParams({
  pagination:'cursor',origin:'general',...params,
}))).body;

test('verified channel addresses support Cyrillic and handle search without relabeling posts',()=>{
  const items=[
    item('lach',{platform:'telegram',url:'https://t.me/s/LachenTYT/52?single'}),
    item('stern',{platform:'telegram',source_name:'STERNENKO',url:'https://t.me/ssternenko/23'}),
    item('x',{platform:'x',url:'https://twitter.com/sternenko/status/91'}),
    item('fb',{platform:'facebook',source_url:'https://www.facebook.com/sternenko/'}),
    item('ig',{platform:'instagram',source_id:'account',url:'https://www.instagram.com/p/Abc/'}),
    item('other',{platform:'telegram',url:'https://t.me/ssternenko_news/1'}),
    item('wrong',{platform:'telegram',url:'https://t.me/sternenko/1'}),
    item('host',{platform:'telegram',url:'https://example.org/t.me/ssternenko/1'}),
    item('query',{platform:'telegram',url:'https://t.me/not_this/1?ref=ssternenko'}),
    item('snippet',{platform:'x',source_match:'search_query_only',source_url:'https://x.com/sternenko'}),
  ];
  const registered=[{id:'account',platform:'instagram',name:'STERNENKO',url:'https://instagram.com/s_sternenko'}];
  const respond=createWorkspaceData({items},null,registered);
  const find=(search,params={})=>read(respond,{origin:'all',search,...params}).posts.map(p=>p.id);
  assert.deepEqual(find('лачен'),['lach']);
  assert.deepEqual(find('@LachenTYT'),['lach']);
  assert.deepEqual(find('@ssternenko'),['stern']);
  assert.deepEqual(find('https://t.me/lachentyt'),['lach']);
  assert.deepEqual(find('СТЕРНЕНКО'),['x','stern','ig','fb']);
  assert.deepEqual(find('стерненко',{platform:'telegram'}),['stern']);
  assert.deepEqual(find('стерненко',{origin:'dsns'}),[]);
  assert.deepEqual(find('Instagram.com/s_sternenko'),['ig']);
  assert.deepEqual(find('стерненко',{from:'2026-02-13'}),[]);
  const row=read(respond,{search:'стерненко',platform:'telegram'}).posts[0];
  assert.equal(row.sourceName,'STERNENKO');
  assert.equal(row.text,'текст');
  assert.equal(row.searchAliases,undefined);
  const registry=JSON.parse(respond('/api/sources')).body.sources;
  assert.match(registry.find(s=>s.id==='instagram:account').searchAliases,/Стерненко/);
  assert.match(registry.find(s=>s.id==='telegram:t.me/LachenTYT').searchAliases,/Лачен/);
});

test('descending true publication order, stable id ties, default 50 and dedup',()=>{
  const numbered=Array.from({length:83},(_,i)=>item('row-'+String(i).padStart(3,'0'))).reverse();
  const posts=[item('old',{published_at:old,discovered_at:'2026-03-01T00:00:00Z'}),
    ...numbered,item('undated',{published_at:null}),item('estimated',{published_at:'2026-02-20T01:00:00Z',published_at_is_estimated:true}),
    item('dsns',{origin:'dsns'}),item('sample',{sample:true})];
  const respond=model(posts);
  const a=read(respond), b=read(respond,{cursor:a.nextCursor});
  assert.equal(a.posts.length,50);
  assert.equal(a.totalMatched,86);
  assert.equal(a.posts[0].id,'row-082');
  assert.equal(a.posts.at(-1).id,'row-033');
  assert.equal(b.posts[0].id,'row-032');
  assert.deepEqual(b.posts.slice(-3).map(p=>p.id),['old','estimated','undated']);
  assert.equal(b.nextCursor,null);
  assert.equal(new Set([...a.posts,...b.posts].map(p=>p.id)).size,86);
});

test('filters happen before slicing; cursor cannot cross origin or filters',()=>{
  const respond=model([item('a',{title:'Важливо',keywords:['Вибране']}),
    item('b',{title:'Важливо',keywords:['Вибране']}),
    item('c',{title:'Важливо',keywords:['Вибране'],platform:'telegram'}),
    item('d',{title:'Важливо',keywords:['Вибране'],published_at:old}),
    item('e',{origin:'dsns',region:'Львівська',keywords:['Вибране']})],{feedKeyword:'вибране'});
  const q={search:'важливо',platform:'rss',from:'2026-02-12',to:'2026-02-12',keyword:'вибране',limit:1};
  const first=read(respond,q);
  assert.equal(first.totalMatched,2);
  assert.deepEqual(read(respond,{...q,cursor:first.nextCursor}).posts.map(p=>p.id),['a']);
  assert.equal(read(respond,{...q,origin:'dsns',cursor:first.nextCursor}).error,'invalid_cursor');
  assert.equal(read(respond,{...q,platform:'telegram',cursor:first.nextCursor}).error,'invalid_cursor');
  assert.equal(read(respond,{...q,cursor:'malformed@'}).error,'invalid_cursor');
  assert.deepEqual(read(respond,{origin:'dsns',region:'Львівська',search:'львівська'}).posts.map(p=>p.id),['e']);
  const legacy=JSON.parse(respond('/api/posts?origin=dsns')).body;
  assert.deepEqual(legacy.posts.map(p=>p.id),['e']); assert.equal('nextCursor' in legacy,false);
});

test('cursor is independent of retained anchor record and never repeats newer inserts',()=>{
  const a=item('a'), b=item('b'), c=item('c');
  const first=read(model([a,b,c]),{limit:2});
  const changed=model([item('new',{published_at:'2026-02-13T00:00:00Z'}),a,c]);
  assert.deepEqual(read(changed,{cursor:first.nextCursor,limit:2}).posts.map(p=>p.id),['a']);
});

test('compact, HOT and full archive select identical ties and preserve microseconds',()=>{
  const tied=Array.from({length:630},(_,i)=>item('b'+String(i).padStart(4,'0'))).reverse();
  const newer=item('a',{published_at:'2026-02-12T08:00:00.000001+00:00'});
  const compact=read(model([newer,...tied.slice(0,149)]));
  const hot=read(model([newer,...tied]));
  assert.deepEqual(compact.posts.map(p=>p.id),hot.posts.map(p=>p.id));
  assert.equal(hot.posts[0].id,'a');
  assert.deepEqual(read(model([newer,...tied]),{cursor:compact.nextCursor}).posts.map(p=>p.id),tied.slice(49,99).map(p=>p.id));
  const unicode=read(model([item('post:\uE000'),item('post:😀')]));
  assert.deepEqual(unicode.posts.map(p=>p.id),['post:😀','post:\uE000']);
  const oldCursor=compact.nextCursor;
  const bits=JSON.parse(Buffer.from(oldCursor,'base64url').toString());bits[0]=1;
  assert.equal(read(model(tied),{cursor:Buffer.from(JSON.stringify(bits)).toString('base64url')}).error,'invalid_cursor');
});
