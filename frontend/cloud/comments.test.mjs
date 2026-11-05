import test from 'node:test';
import assert from 'node:assert/strict';
import {matches,candidatePages,groupComments,threadOrder} from './comments.mjs';
const row={id:'1',post_id:'p1',platform:'telegram',source_id:'s',source_name:'Джерело',text:'Пожежа ліквідована',author:'Автор',published_at:'2026-11-04T23:30:00Z',sentiment:'unknown'};
test('comment filters combine Ukrainian search and Kyiv publication day',()=>{
  assert.equal(matches(row,{query:'ПОЖЕЖА',platform:'telegram',source:'s',from:'2026-11-05',to:'2026-11-05',post:'p1'}),true);
  assert.equal(matches(row,{from:'2026-11-06'}),false);
  assert.equal(matches(row,{sentiment:'positive'}),false);
  assert.equal(matches(row,{post:'other'}),false);
});
test('page metadata prunes platform source post and date without downloading bodies',()=>{
  const p={id:'page',platforms:['telegram'],sources:['s'],posts:['p1'],first:row.published_at,last:row.published_at};
  const catalog={pages:[p,{...p,id:'other',platforms:['youtube']}]};
  assert.equal(candidatePages(catalog,{platform:'telegram',post:'p1',from:'2026-11-05'}).length,1);
  assert.equal(candidatePages(catalog,{source:'else'}).length,0);
});
test('one discussion spans pages, deduplicates rows and orders replies under parents',()=>{
  const rows=[{...row,id:'reply',parent_id:'root'},{...row,id:'other',post_id:'p2'},
    {...row,id:'root'},{...row,id:'reply',parent_id:'root',text:'Updated'}];
  const groups=groupComments(rows);
  assert.equal(groups.length,2);assert.equal(groups[0].comments.length,2);
  assert.deepEqual(threadOrder(groups[0].comments).map(({row,depth})=>[row.id,depth]),[['root',0],['reply',1]]);
  assert.equal(groups[0].comments[0].text,'Updated');
  assert.equal(threadOrder([{...row,id:'a',parent_id:'b'},{...row,id:'b',parent_id:'a'}]).length,2);
});
