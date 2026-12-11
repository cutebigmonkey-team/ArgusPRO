import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {rowChecksum} from './analysis.mjs';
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

test('on a failed score read, the report verifies only missing in-period rows from live Analytics',async()=>{
  const one=post('one'),unit=post('unit','facebook','dsns'),edited=post('edited');
  const expired={...post('old'),published_at:'2026-12-10T08:59:59Z'};
  const full=snapshot(14,one,unit,{...edited,text:'Змінена версія.'},expired);
  const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
  const score=(row,value)=>({version:'argus-dsns-v1',status:'completed',
    content_sha256:rowChecksum(row,hash),assessments:{sentiment:{value}}});
  const scores={format:'argus-typesafe-v1',snapshot_sha256:full.snapshot_sha256,
    assessments:Object.fromEntries([one,unit,edited,expired].map(row=>[row.id,score(row,'negative')]))};
  const view={snapshot:{...snapshot(13),projection:true},scores};
  let current=view,checks=0;
  const fresh={assessments:{one:score(one,'positive')},incomplete:true};
  const drive={readArchive:async()=>full,readAnalysis:async()=>fresh,checksum:bytes=>{checks++;return hash(bytes);}};
  const load=workspaceReportInputs(drive,noAuth,null,()=>current);
  const read=()=>load(()=>({}),true,null,null,now);
  const result=await read();
  assert.deepEqual(Object.keys(result.analysis.assessments).sort(),['one','unit']);
  assert.equal(checks,2); // edited and official only
  assert.equal(result.analysis.incomplete,true);
  assert.deepEqual(Object.keys(fresh.assessments),['one']);
  const stats=report(result).statistics;
  assert.equal(stats.positive,1);assert.equal(stats.negative,1);assert.equal(stats.assessed,2);
  assert.equal(stats.posts,3);
  drive.readAnalysis=async()=>{throw new Error('timeout');};
  const restored=await read();
  assert.equal(report(restored).statistics.assessed,2);
  assert.match(restored.warning,/частину/);
  for(const unsafe of [null,{...view,loading:true},{...view,stale:true},{...view,scoreError:true},
      {...view,snapshot:{...view.snapshot,liveSequence:14,live_sha256:head(14,'fork').sha}}]){
    current=unsafe;
    assert.equal((await read()).analysis,null);
  }
  current=view;
  drive.checksum=bytes=>{current=null;return hash(bytes);};
  assert.equal((await read()).analysis,null);
  current=view;
  checks=0;
  drive.checksum=bytes=>{checks++;return hash(bytes);};
  drive.readAnalysis=async()=>null;
  assert.equal((await read()).analysis,null);
  assert.equal(checks,0);
});

test('a timed-out receipt stream keeps restored scores partial and dates only surviving daily revisions',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const first=post('streamed'),second=post('restored'),superseded=post('earlier');
  const expired={...post('replacement'),identity_aliases:[superseded.id],published_at:'2026-12-10T08:59:59Z'};
  const full=snapshot(14,first,second,superseded,expired);
  const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
  const score=(row,updated_at)=>({version:'argus-dsns-v1',status:'completed',updated_at,
    content_sha256:rowChecksum(row,hash),assessments:{sentiment:{value:'positive'}}});
  const latest='2026-12-11T08:30:00Z',unrelated='2026-12-11T08:59:59Z';
  const scores={snapshot_sha256:full.snapshot_sha256,updated_at:unrelated,assessments:{
    restored:score(second,latest),earlier:score(superseded,unrelated),replacement:score(expired,unrelated)}};
  const view={snapshot:{...snapshot(13),projection:true},scores};
  const streamed={assessments:{streamed:score(first,'2026-12-11T08:15:00Z')}};
  let start,checks=0;
  const ready=new Promise(resolve=>{start=resolve;});
  const drive={readArchive:async()=>full,checksum:bytes=>{checks++;return hash(bytes);},
    readAnalysis:(_,{onVerified})=>{onVerified(streamed);start();return new Promise(()=>{});}};
  const load=workspaceReportInputs(drive,noAuth,null,()=>view);
  const reading=load(()=>({}),true,null,null,now);
  await ready;
  t.mock.timers.tick(30000);
  const result=await reading;
  assert.equal(result.analysis.incomplete,true);
  assert.equal(result.analysis.updated_at,latest);
  assert.deepEqual(Object.keys(result.analysis.assessments).sort(),['restored','streamed']);
  assert.equal(checks,1);
  assert.equal(report(result).statistics.assessed,2);
  assert.equal(streamed.incomplete,undefined);
});
