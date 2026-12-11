import test from 'node:test';
import assert from 'node:assert/strict';
import {growingWindow,progressWindow} from './reports.mjs';
import {createJournal} from './journal.mjs';

const now=new Date('2031-06-17T12:00:00Z');
const date='2031-06-17T11:00:00Z';
const row=(id,extra={})=>({id,platform:'rss',files:[],text:'Test',published_at:date,observed_at:date,...extra});
const score={status:'completed',version:'argus-dsns-v1',assessments:{topic:{value:'rescue'}}};
const head={sha:'a'.repeat(64),last:41};
const inputs={snapshot:{partial:true,live_sha256:head.sha,liveSequence:head.last,
  items:[row('same'),row('updated'),row('old-key'),row('moved')]},
  analysis:{assessments:{same:score,updated:score,'old-key':score}},commentEvidence:new Map()};
test('equal timestamps preserve archive alias order including a corrected publication date',async()=>{
  const cursor={...head,id:'fixturePage0001',first:40};
  const base={items:[],packages:[],live_checkpoint:{id:'fixturePage0000',first:1,last:39,sha:'b'.repeat(64)}};
  const latest=row('new-key',{identity_aliases:['old-key'],published_at:'2031-06-16T10:00:00Z'});
  let partial;
  const complete=await createJournal()(base,cursor,async()=>({items:[row('old-key'),latest],previous:base.live_checkpoint}),
    (status,peek,preview)=>{
      if(status.pages)partial=growingWindow({...inputs,snapshot:{...inputs.snapshot,items:[latest]}},preview,now);
    });
  assert.equal(complete.items.length,1);
  assert.equal(complete.items[0].published_at,latest.published_at);
  assert.deepEqual(partial.snapshot.items,[]);
});
test('verified progress only expands the exact head, never a complete archive or a fork',()=>{
  const unread={...head,rows:()=>assert.fail('do not enumerate')};
  for(const patch of [{last:40},{last:42},{sha:'b'.repeat(64)},{last:null},{sha:''}])
    assert.equal(growingWindow(inputs,{...unread,...patch},now),null);
  assert.equal(growingWindow({...inputs,snapshot:{...inputs.snapshot,partial:false}},unread,now),null);
});

test('a moving feed uses one independently verified replay without mixing revisions or lowering the completion threshold',async()=>{
  const checkpoint={id:'fixturePage0001',first:1,last:37,sha:'e'.repeat(64)};
  const prior={id:'fixturePage0002',first:38,last:38,sha:'d'.repeat(64)};
  const current={id:'fixturePage0003',first:39,last:40,sha:'b'.repeat(64)};
  const base={items:[row('base')],packages:[],live_checkpoint:checkpoint};
  let checks=0;
  const result=await createJournal()(base,current,async ref=>{
    if(ref===current)return {items:[row('same'),row('updated',{text:'Another revision'})],previous:prior};
    return {items:[row('later',{published_at:'2031-06-18T10:00:00Z'})],previous:checkpoint};
  },(status,lookup,preview)=>{
    if(status.pages!==1)return;
    checks++;
    assert.equal(progressWindow(inputs,preview,now,3),null);
    const replies=new Map([['reply',now.getTime()]]);
    const expanded=progressWindow({...inputs,commentEvidence:new Map([['same',replies],['updated',replies]])},preview,now,1);
    assert.deepEqual(expanded.snapshot.items.map(p=>p.id),['base','same','updated']);
    assert.equal(expanded.snapshot.liveSequence,current.last);
    assert.equal(expanded.snapshot.live_sha256,current.sha);
    assert.equal(expanded.snapshot.partial,true);
    assert.deepEqual(expanded.snapshot.requiredHead,head);
    assert.deepEqual(Object.keys(expanded.analysis.assessments),['same']);
    assert.deepEqual([...expanded.commentEvidence.keys()],['same']);
    assert.equal(expanded.commentEvidence.get('same'),replies);
    assert.equal(progressWindow(inputs,{...preview,sha:'f'.repeat(64)},now,1,expanded.snapshot),null);
    assert.equal(progressWindow(inputs,{...preview,last:39},now,1,expanded.snapshot),null);
    const unread={...preview,baseRows(){assert.fail('fork or unanchored feed');}};
    for(const patch of [{last:41},{last:42},{last:0},{sha:''}])
      assert.equal(progressWindow(inputs,{...unread,...patch},now,1),null);
    assert.equal(progressWindow({...inputs,snapshot:{...inputs.snapshot,partial:false}},unread,now,1),null);
  });
  assert.equal(checks,1);
  assert.equal(result.liveSequence,40);
  assert.equal(result.items.length,4);
  assert.equal(base.items.length,1);
});

test('only explicit first discoveries survive the preview as undated entries until a publication date arrives',()=>{
  const missing=(id,extra)=>row(id,{published_at:null,discovered_at:date,...extra});
  const shown=growingWindow({...inputs,snapshot:{...inputs.snapshot,items:[missing('fixed')]}},
    {...head,*rows(){
      yield missing('undated');
      yield missing('refreshed',{discovered_at:null});
      yield missing('expired',{discovered_at:'2031-06-16T11:59:59Z'});
      yield row('fixed',{published_at:'2031-06-15T11:00:00Z'});
      yield row('normal');
    }},now);
  assert.deepEqual(shown.snapshot.items.map(p=>p.id),['undated','normal']);
});
test('deduplicate before applying the cutoff and retain only identical, already scored versions',()=>{
  const original=structuredClone(inputs);
  const fresh={...head,*rows(){
    yield row('same');
    yield row('updated',{text:'Revision'});
    yield row('new-key',{identity_aliases:['old-key']});
    yield row('moved',{published_at:'2031-06-15T11:00:00Z'});
    yield row('new');
    yield row('bad',{sample:true});
    yield row('later',{published_at:'2031-06-17T12:00:01Z'});
    yield row('boundary',{published_at:'2031-06-16T12:00:00Z'});
  }};
  const result=growingWindow(inputs,fresh,now);
  assert.equal(result.snapshot.partial,true);
  assert.equal(result.snapshot.liveSequence,head.last);
  assert.deepEqual(result.snapshot.items.map(p=>p.id).sort(),['boundary','new','new-key','same','updated']);
  assert.equal(result.snapshot.items.find(p=>p.id==='updated').text,'Revision');
  assert.equal(result.analysis.incomplete,true);
  assert.deepEqual(Object.keys(result.analysis.assessments),['same']);
  assert.equal(result.commentEvidence,inputs.commentEvidence);
  assert.deepEqual(inputs,original);
});
