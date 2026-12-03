import assert from 'node:assert/strict';
import test from 'node:test';
import {createJournal} from './journal.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

test('verified compaction skips old pages and resumes deltas without duplicate rows',async()=>{
  const ref=n=>({first:n,last:n,id:'file000000'+n,sha:String(n).padStart(64,'0')});
  const post=id=>({id,text:id,platform:'rss',files:[],origin:'general',published_at:'2026-11-05T10:00:00Z',observed_at:'2026-11-05T10:00:00Z'});
  const read=createJournal(),base={items:[post('a'),post('b')],packages:[],live_checkpoint:ref(2)};
  assert.equal(await read(base,ref(2),()=>assert.fail('old page fetched')),base);
  const result=await read(base,ref(3),async r=>{assert.equal(r.last,3);return {previous:ref(2),items:[post('c')],updated_at:'2026-11-05T11:00:00Z'};});
  assert.equal(result.items.length,3);
  assert.equal(result.updated_at,'2026-11-05T11:00:00Z');
  const compacted={...result,live_checkpoint:ref(3)};
  assert.equal((await createJournal()(compacted,ref(3),()=>assert.fail())).items.length,3);
});

test('a broken LIVE tail still returns the verified base instead of failing closed',async()=>{
  const ref=n=>({first:n,last:n,id:'file000000'+n,sha:String(n).padStart(64,'a')});
  const post=id=>({id,text:id,platform:'rss',files:[],origin:'general',published_at:'2026-11-05T10:00:00Z',observed_at:'2026-11-05T10:00:00Z'});
  const base={items:[post('a'),post('b')],packages:[],updated_at:'2026-11-05T10:00:00Z',live_checkpoint:ref(2)};
  const read=createJournal();
  const missing=await read(base,null,()=>assert.fail('tail must not be fetched'));
  assert.equal(missing.live_degraded,'missing_head');
  assert.deepEqual(missing.items.map(p=>p.id),['a','b']);
  const gap=await read(base,{...ref(2),sha:String(9).padStart(64,'b')},()=>assert.fail('gap must not be fetched'));
  assert.equal(gap.live_degraded,'gap');
  assert.equal(gap.items.length,2);
  const incomplete=await read(base,ref(4),async()=>({previous:null,items:[post('c')]}));
  assert.equal(incomplete.live_degraded,'incomplete');
  assert.deepEqual(incomplete.items.map(p=>p.id),['a','b']);
});

test('disconnect midway through catch-up, retry, duplicate and late publication',async()=>{
  const journal=createJournal(), pages=new Map();
  const ref=n=>({first:n,last:n,id:'file000000'+n,sha:String(n).padStart(64,'0')});
  const post=(id,date,origin)=>({id,text:id,platform:'rss',files:[],origin,published_at:date,observed_at:date});
  const one=post('a','2026-11-03T10:00:00Z','general'), two=post('b','2026-11-03T09:00:00Z','general'), three=post('c','2026-11-03T11:00:00Z','dsns');
  for(const [i,row] of [one,two,three].entries()) pages.set(i+1,{previous:i?ref(i):null,items:[row]});
  const base={items:[one],packages:[]}, load=async r=>pages.get(r.last);
  assert.equal((await journal(base,ref(1),load)).items.length,1);
  await assert.rejects(journal(base,ref(3),async r=>{if(r.last===2) throw Error('offline');return load(r);}));
  const snap=await journal(base,ref(3),load);
  assert.equal(snap.items.length,3);
  const api=createWorkspaceData(snap);
  assert.deepEqual(JSON.parse(api('/api/posts?origin=general')).body.posts.map(p=>p.id),['a','b']);
  assert.deepEqual(JSON.parse(api('/api/posts?origin=dsns')).body.posts.map(p=>p.id),['c']);
  assert.equal(await journal(base,ref(3),()=>assert.fail()),snap);
});

test('a later observation keeps the publication date, media and counters', async () => {
  const journal = createJournal();
  const ref = n => ({first:n, last:n, id:'file000000'+n, sha:String(n).padStart(64,'b')});
  const base = {items:[{id:'a', text:'було', platform:'rss', files:[], origin:'general', published_at:'2026-11-01T08:00:00Z', observed_at:'2026-11-01T08:00:00Z', media_urls:['https://cdn.example/a.jpg'], engagement:{views:4}}], packages:[]};
  const row = {id:'a', text:'було', platform:'rss', files:[], origin:'general', published_at:null, observed_at:'2026-11-02T08:00:00Z', media_urls:[], engagement:null};
  const snap = await journal(base, ref(1), async () => ({previous:null, items:[row], updated_at:'2026-11-02T08:00:00Z'}));
  assert.equal(snap.items[0].published_at, '2026-11-01T08:00:00Z');
  assert.deepEqual(snap.items[0].media_urls, ['https://cdn.example/a.jpg']);
  assert.deepEqual(snap.items[0].engagement, {views:4});
});
