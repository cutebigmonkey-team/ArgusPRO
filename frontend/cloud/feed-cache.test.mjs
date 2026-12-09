import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createFeedCache} from './feed-cache.mjs';

// A single-slot IDB fake for scope and revision behavior; no disk or network.
function fakeDB() {
  let value, hasStore=false, tail=Promise.resolve();
  return { get value(){return value;}, open(){
    const request={};
    queueMicrotask(()=>{
      request.result={createObjectStore(){hasStore=true;},close(){},transaction(){
        const tx={abort(){tx.onabort?.();},objectStore(){return {
          get(){
            const read={};
            tail=tail.then(()=>{
              read.result=structuredClone(value);
              read.onsuccess();
              tx.oncomplete();
            });return read;
          },
          put(next){value=structuredClone(next);},
          delete(){value=undefined;},
        };}};
        return tx;
      }};
      if(!hasStore)request.onupgradeneeded();
      request.onsuccess();
    });return request;
  }};
}
const envelope=(last,sha='a'.repeat(64),payload='{"general":[],"dsns":[]}')=>({
  schema:1,generated_at:'2026-12-05T08:00:00Z',head:{id:'file_abcdefghij',sha:'b'.repeat(64),first:1,last},
  sha256:sha,payload,access_token:'must-not-persist',
});
const setup=()=>{
  const db=fakeDB();
  let time=Date.parse('2026-12-05T09:00:00Z');
  const tab=()=>createFeedCache({factory:()=>db,fingerprint:async id=>'hash:'+id,now:()=>time});
  return {db,tab,tick:ms=>{time+=ms;}};
};

test('persisted preview is hidden before session and restored after same account is confirmed',async()=>{
  const {tab,db}=setup(), a=tab();
  assert.equal(await a.read(),null);
  assert.equal(await a.remember(envelope(10)),false);
  await a.bind('abc');assert.equal(await a.remember(envelope(10)),true);
  assert.equal(db.value.envelope.access_token,undefined);
  a.unbind();
  assert.equal(await a.read(),null);
  const next=tab();
  assert.equal(await next.read(),null);
  await next.bind('abc');
  assert.equal((await next.read()).head.last,10);
});

test('switching accounts erases data and prevents in-flight writes from an older tab',async()=>{
  const {tab}=setup(), a=tab(), b=tab();
  await a.bind('abc'); await a.remember(envelope(10));
  await b.bind('def');assert.equal(await b.read(),null);
  assert.equal(await a.read(),null);
  assert.equal(await a.remember(envelope(12)),false);
  assert.equal(await b.remember(envelope(15)),true);
  await b.clear();assert.equal(await b.read(),null);
  await a.bind('abc');assert.equal(await a.read(),null);
});

test('old revisions, conflicting same-head revisions and oversize UTF-8 are rejected',async()=>{
  const {tab,tick}=setup(), a=tab();
  await a.bind('abc');
  assert.equal(await a.remember(envelope(10)),true);
  assert.equal(await a.remember(envelope(9,'c'.repeat(64))),false);
  assert.equal(await a.remember({...envelope(10,'d'.repeat(64)),head:{...envelope(10).head,sha:'d'.repeat(64)}}),false);
  assert.equal(await a.remember(envelope(11,'c'.repeat(64),'⚡'.repeat(750000))),false);
  assert.equal((await a.read()).head.last,10);
  tick(86400001);
  assert.equal(await a.read(),null);
});

test('blocked storage has no effect on live feed',async()=>{
  const a=createFeedCache({factory:()=>{throw new Error('blocked');},fingerprint:async id=>id});
  await a.bind('abc');assert.equal(await a.read(),null);assert.equal(await a.remember(envelope(1)),false);
});
