import test from 'node:test';
import assert from 'node:assert/strict';
import {growingWindow} from './reports.mjs';

const now=new Date('2031-06-17T12:00:00Z');
const date='2031-06-17T11:00:00Z';
const row=(id,extra={})=>({id,platform:'rss',text:'Test',published_at:date,observed_at:date,...extra});
const score={status:'completed',version:'argus-dsns-v1',assessments:{topic:{value:'rescue'}}};
const head={sha:'a'.repeat(64),last:41};
const inputs={snapshot:{partial:true,live_sha256:head.sha,liveSequence:head.last,
  items:[row('same'),row('updated'),row('old-key'),row('moved')]},
  analysis:{assessments:{same:score,updated:score,'old-key':score}},commentEvidence:new Map()};
test('verified progress only expands the exact head, never a complete archive or a fork',()=>{
  const unread={...head,rows:()=>assert.fail('do not enumerate')};
  for(const patch of [{last:40},{last:42},{sha:'b'.repeat(64)},{last:null},{sha:''}])
    assert.equal(growingWindow(inputs,{...unread,...patch},now),null);
  assert.equal(growingWindow({...inputs,snapshot:{...inputs.snapshot,partial:false}},unread,now),null);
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
