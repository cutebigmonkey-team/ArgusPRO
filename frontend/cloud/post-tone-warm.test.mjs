import test from 'node:test';
import assert from 'node:assert/strict';
import {warmPostTone,toneForRow,summarizePostTone} from './post-tone.mjs';

function idleQueue(t){
  const pending=[];
  const previous=Object.getOwnPropertyDescriptor(globalThis,'requestIdleCallback');
  globalThis.requestIdleCallback=callback=>pending.push(callback);
  t.after(()=>{
    if(previous)Object.defineProperty(globalThis,'requestIdleCallback',previous);
    else delete globalThis.requestIdleCallback;
  });
  return async (remaining=0)=>{
    assert.ok(pending.length);
    pending.shift()({timeRemaining:()=>remaining,didTimeout:false});
    await Promise.resolve();
  };
}

test('both feeds warm in idle slices, share one run and abort before the next slice',async t=>{
  const next=idleQueue(t);
  let active=true;
  const reads=new Set();
  const rows=['general','dsns','general'].map((origin,i)=>({
    origin,id:String(i),get text(){reads.add(i);return 'Дякую вам за допомогу!';},
  }));
  const pending=warmPostTone(rows,{active:()=>active});
  assert.equal(warmPostTone(rows),pending);
  assert.equal(reads.size,0);
  await next();
  assert.deepEqual([...reads],[0]);
  await next();
  assert.deepEqual([...reads],[0,1]);
  active=false;
  const replacement=warmPostTone(rows);
  await next();
  await pending;
  assert.deepEqual([...reads],[0,1]);
  assert.equal(warmPostTone(rows),replacement);
  for(let i=0;i<rows.length;i++)await next();
  await replacement;
  assert.deepEqual([...reads],[0,1,2]);
});

test('timer fallback skips samples, keeps abstentions and rechecks edited text',async()=>{
  const rows=[
    {id:'a',text:'Відомо про загибель двох людей.'},
    {id:'b',text:'Дякую вам за допомогу!'},
    {id:'c',text:'https://example.org/'},
    {sample:true,get text(){throw new Error('sample');}},
  ];
  await warmPostTone(rows);
  const originals=new Map(rows.map(row=>[row.id,row]));
  const totals=()=>summarizePostTone(rows.slice(0,3),originals);
  const first=toneForRow(rows[0]);
  assert.deepEqual(totals(),{positive:1,negative:1,neutral:0,unclassified:1});
  assert.equal(first,toneForRow(rows[0]));
  rows[0].text=rows[1].text;
  assert.deepEqual(totals(),{positive:2,negative:0,neutral:0,unclassified:1});
});
