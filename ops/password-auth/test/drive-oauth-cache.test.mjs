import assert from 'node:assert/strict';
import {test} from 'node:test';
import {DriveReader} from '../src/drive.mjs';

test('Drive OAuth refresh is isolated, shared, and expired or invalidated safely', async()=>{const base={client_id:'fixture-id',client_secret:'fictional-only',refresh_token:'fixture-refresh'};
const reader=(oauth=base,folderId='folder_fixture_a')=>new DriveReader({oauth,folderId});
let now=1790000000000,calls=0,gets=0,status=200,lastToken;
const realTime=Date.now,realWarn=console.warn,realFetch=globalThis.fetch,logs=[];
Date.now=()=>now;console.warn=(...args)=>logs.push(args);
let gate;
globalThis.fetch=async (url,options)=>{
  if(url.includes('oauth2')) {
    const n=++calls;
    if(gate)await gate;
    return Response.json({access_token:'test'+n,expires_in:120});
  }
  assert.ok(options.signal instanceof AbortSignal);
  lastToken=options.headers.Authorization; gets++;
  return Response.json({parents:['folder_fixture_a']},{status});
};
try {
  let release;gate=new Promise(r=>release=r);
  const parallel=Promise.all(Array.from({length:25},()=>reader({...base}).access()));
  await new Promise(r=>setImmediate(r));assert.equal(calls,1);
  release();await parallel;gate=null;
  const a=reader();const b=reader({...base},'folder_fixture_b');
  a.known.add('sample_file_123');assert.equal(b.known.has('sample_file_123'),false);
  assert.equal(await b.access(),'test1');
  await assert.rejects(b.ensureInFolder('sample_file_123'),e=>e.status===403);
  assert.equal(calls,1);
  now+=108001;
  assert.equal(await reader().access(),'test2');
  for(const key of ['client_id','client_secret','refresh_token']) {
    const expected='test'+(calls+1);
    assert.equal(await reader({...base,[key]:'changed'}).access(),expected);
  }
  const active=reader();
  await active.access();const before=calls;
  status=500;const oldGets=gets;
  await assert.rejects(active.fetchDrive('files/sample_file_123'),e=>e.status===502&&e.message==='drive_get_status');
  assert.equal(gets-oldGets,2);assert.equal(calls,before);
  status=403;
  await assert.rejects(active.fetchDrive('files/sample_file_123'),e=>e.status===403);
  assert.equal(calls,before);
  status=401;
  await assert.rejects(active.fetchDrive('files/sample_file_123'),e=>e.status===502);
  status=200;
  await active.fetchDrive('files/sample_file_123');
  assert.equal(lastToken,'Bearer test'+(before+1));assert.equal(calls,before+1);
  assert.ok(logs.some(x=>x.join(' ')==='argus_drive_upstream_error drive_get_status 401'));
  assert.ok(!JSON.stringify(logs).includes('test'+(before+1)));
  console.log('PASS: concurrent refresh, expiry, config isolation, folder auth, bounded retry, rejection and sanitized diagnostics');
}finally{Date.now=realTime;console.warn=realWarn;globalThis.fetch=realFetch;}

});
