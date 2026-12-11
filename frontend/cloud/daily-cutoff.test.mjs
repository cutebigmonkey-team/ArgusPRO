import test from 'node:test';
import assert from 'node:assert/strict';
import {kyivReportCutoff,workspaceReportInputs} from './reports.mjs';
import {archiveReport} from './archive-report.mjs';

const now=new Date('2026-12-11T10:00:00Z');
const row=(id,origin,published_at)=>({id,origin,published_at,platform:'rss',text:'ДСНС провела навчання.'});
const deny=()=>assert.fail('Unexpected sign-out');

test('optional Kyiv cutoff freezes a daily window for both feeds, independent of device time zone',()=>{
  assert.equal(kyivReportCutoff('',now),now);
  assert.equal(kyivReportCutoff('2026-07-02T12:00',now).toISOString(),'2026-07-02T09:00:00.000Z');
  const end=kyivReportCutoff('2026-12-10T23:45:12',now);
  assert.equal(end.toISOString(),'2026-12-10T21:45:12.000Z');
  const items=[row('old','general','2026-12-09T21:45:11Z'),row('first','general','2026-12-09T21:45:12Z'),
    row('last','dsns','2026-12-10T21:45:12Z'),row('future','dsns','2026-12-10T21:45:13Z')];
  const report=archiveReport({items},null,{period:'24h',platform:'all',region:'all',dsns:false},end);
  assert.equal(report.filters.end-report.filters.start,86400);
  assert.deepEqual(report.statistics.origins,{general:1,dsns:1,unknown:0});
  for(const value of ['2026-02-31T12:00','2026-03-29T03:10','2026-10-25T03:10','2026-12-11T12:01'])
    assert.throws(()=>kyivReportCutoff(value,now));
});

test('when every feed is unavailable, the reader can recover verified rows but never labels them complete',async()=>{
  const recovered=row('proof','dsns','2026-12-11T09:45:00Z');
  const load=workspaceReportInputs({
    readArchive:async()=>null,
    readAnalysis:async snapshot=>{
      assert.equal(snapshot.partial,true);
      assert.deepEqual(snapshot.items,[]);
      snapshot.items.push(recovered);
      return {assessments:{}};
    },
  },deny);
  const result=await load(()=>({}),true);
  assert.equal(result.snapshot.partial,true);
  assert.deepEqual(result.snapshot.items,[recovered]);
  assert.match(result.warning,/частиною/);
});

test('slow journal reuses its preview read then upgrades from that same replay',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const first=row('preview','general','2026-12-11T09:40:00Z');
  const full={items:[first,row('unit','dsns','2026-12-11T09:45:00Z')]};
  let scores=0,finish,shown;
  const preview=new Promise(resolve=>{shown=resolve;});
  const load=workspaceReportInputs({
    readArchive:()=>new Promise(resolve=>{finish=resolve;}),
    readRecentFeed:async()=>({items:[first]}),
    readAnalysis:async()=>{scores++;return null;},
  },deny);
  const pending=load(()=>({}),true,shown);
  t.mock.timers.tick(1200);
  assert.equal((await preview).snapshot.partial,true);
  t.mock.timers.tick(43800);
  const result=await pending;
  assert.equal(scores,1);
  finish(full);
  assert.equal((await result.completeArchive()).snapshot,full);
  assert.equal(scores,2);
});
