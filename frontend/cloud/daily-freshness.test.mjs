import test from 'node:test';
import assert from 'node:assert/strict';
import {workspaceReportInputs} from './reports.mjs';
import {archiveReport} from './archive-report.mjs';

const now=new Date('2026-12-11T09:00:00Z');
const head=(last,suffix=String(last))=>({id:'feed-page-'+suffix,first:last,last,sha:suffix.padStart(64,'a')});
const post=(id,platform='telegram',origin='general')=>({id,platform,origin,
  published_at:'2026-12-11T08:10:00Z',text:'Рятувальники допомогли жителям громади.'});
const noAuth=()=>assert.fail('unexpected logout');
const index=(last,...items)=>({head:head(last),items});
const snapshot=(seq,...items)=>({snapshot_sha256:'e'.repeat(64),
  liveSequence:seq,live_sha256:head(seq).sha,items});
const report=({snapshot,analysis})=>archiveReport(snapshot,analysis,
  {period:'24h',platform:'all',region:'all',dsns:false},now);

test('partial daily generation rechecks the index and keeps only projections of the same journal head',async()=>{
  const old=post('old','x'), general=post('today'), unit=post('unit','facebook','dsns');
  const current=index(12,general);
  const session={...index(11,old),projections:[
    index(12,unit,general,post('outside','instagram')),
    index(11,old),{head:head(12,'fork'),items:[post('fork','vk')]}
  ]};
  session.projections[0].items[2].published_at='2026-12-10T08:59:00Z';
  let reads=0;
  const load=workspaceReportInputs({
    readArchive:async()=>null,
    readRecentFeed:async()=>{reads++;return current;},
    readHotFeed:async()=>({...index(12,general),byPlatform:new Map([['instagram',[post('new','instagram')]]])}),
    readAnalysis:async()=>null,
  },noAuth,async()=>session);
  const loaded=await load(()=>({}),true);
  assert.equal(reads,1);
  assert.equal(loaded.snapshot.partial,true);
  assert.equal(loaded.snapshot.live_sha256,head(12).sha);
  const daily=report(loaded);
  assert.deepEqual(daily.statistics.origins,{general:2,dsns:1,unknown:0});
  assert.deepEqual(Object.keys(daily.platform_metrics).sort(),['facebook','instagram','telegram']);
  assert.equal(daily.statistics.posts,3);
  assert.deepEqual(current.items,[general]);
  assert.deepEqual(session.items,[old]);
});

test('partial generation keeps the newer verified workspace when Drive falls back to a stale compact base',async()=>{
  const active=snapshot(19,post('site','website'),post('unit','instagram','dsns'));
  const stale={...snapshot(13,post('older','vk')),live_degraded:'gap'};
  const load=workspaceReportInputs({
    readArchive:async()=>stale,readVerifiedBase:async()=>stale,
    readRecentFeed:async()=>index(14,post('stale-feed','rss')),readAnalysis:async()=>null
  },noAuth);
  const loaded=await load(()=>({snapshot:active}),true);
  assert.equal(loaded.snapshot.partial,true);
  assert.deepEqual(loaded.snapshot.items,active.items);
  assert.equal(loaded.snapshot.live_sha256,active.live_sha256);
});

test('an older replay never replaces a newer verified workspace on the same compact base',async()=>{
  const active=snapshot(20,post('unit','instagram','dsns')), stale=snapshot(18,post('stale','vk'));
  let received;
  const load=workspaceReportInputs({readArchive:async()=>stale,
    readRecentFeed:()=>assert.fail('no preview needed'),
    readAnalysis:async source=>{received=source;return null;}
  },noAuth);
  assert.equal((await load(()=>({snapshot:active}),true)).snapshot,active);
  assert.equal(received,active);
  for(const other of [{...active,partial:true},{...active,live_degraded:'gap'},
    {...active,snapshot_sha256:'c'.repeat(64)},snapshot(16,post('old','x'))]){
    assert.equal((await load(()=>({snapshot:other}),true)).snapshot,stale);
  }
});

test('the fresh index wins an observation tie with cached platform copies, preserving both origins',async()=>{
  const fresh=post('same','facebook','dsns'), cached=post('same','facebook');
  const journalOnly=post('other','x');
  const session={...index(21,cached),projections:[
    index(21,cached),{head:head(21),byPlatform:new Map([['x',[journalOnly]]])}
  ]};
  const load=workspaceReportInputs({
    readArchive:async()=>null,readRecentFeed:async()=>index(21,fresh),
    readAnalysis:async()=>null,
  },noAuth,async()=>session);
  const loaded=await load(()=>({}),true);
  assert.equal(loaded.snapshot.items.find(row=>row.id===fresh.id),fresh);
  assert.deepEqual(report(loaded).statistics.origins,{general:1,dsns:1,unknown:0});
  assert.equal(session.items[0],cached);
});
