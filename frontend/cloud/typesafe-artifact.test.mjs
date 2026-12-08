import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import test from 'node:test';
import {readAnalysisArtifact,validateAnalysisPointer,TYPESAFE_LEGACY_MAX,TYPESAFE_PART_MAX} from './typesafe-artifact.mjs';

const digest = async value=>createHash('sha256').update(value).digest('hex');
const bytes = value=>new TextEncoder().encode(JSON.stringify(value));
const snapshot_sha256='b'.repeat(64);
const legacy={format:'argus-typesafe-v1',snapshot_sha256,
  assessments:{'fixture-post':{status:'completed',version:'argus-dsns-v1',content_sha256:'c'.repeat(64),
    assessments:{critical:{value:true}}}},reports:[{text:'Реальний формат звіту'}],budget:{requests:1}};
const current={...legacy,reports:[{text:'Я'.repeat(TYPESAFE_LEGACY_MAX/2)}]};
async function split() {
  const raw=bytes(current),parts=[],data=new Map();
  for(let start=0;start<raw.length;start+=TYPESAFE_PART_MAX) {
    const chunk=raw.subarray(start,start+TYPESAFE_PART_MAX),id='fixture_blob_'+parts.length;
    parts.push({id,size:chunk.byteLength,sha256:await digest(chunk)});
    data.set(id,chunk);
  }
  return {pointer:{format:'argus-typesafe-catalog-v2',size:raw.byteLength,parts,sha256:await digest(raw),snapshot_sha256},data};
}

test('legacy v1 artifact stays readable and uses exact checksum',async()=>{
  const raw=bytes(legacy);
  const pointer={format:'argus-typesafe-catalog-v1',id:'legacy_fake_001',sha256:await digest(raw),snapshot_sha256};
  assert.deepEqual(await readAnalysisArtifact(pointer,async(id,limit)=>{
    assert.equal(id,pointer.id);assert.equal(limit,TYPESAFE_LEGACY_MAX);return raw;
  },digest),legacy);
  await assert.rejects(readAnalysisArtifact({...pointer,sha256:'d'.repeat(64)},async()=>raw,digest),/контрольна сума/);
});

test('lossless >20 MiB transport preserves exact results, UTF-8 at split points, and reports',async()=>{
  const {pointer,data}=await split();
  assert.ok(pointer.size>TYPESAFE_LEGACY_MAX);
  assert.deepEqual(await readAnalysisArtifact(pointer,async(id,limit)=>{
    assert.ok(limit<=TYPESAFE_PART_MAX);
    return data.get(id);
  },digest),current);
});

test('missing, wrong, misdeclared, reversed or oversize pieces fail closed',async()=>{
  const {pointer,data}=await split();
  const first=pointer.parts[0];
  await assert.rejects(readAnalysisArtifact(pointer,async()=>null,digest),/частини/);
  await assert.rejects(readAnalysisArtifact(pointer,async id=>{
    const chunk=data.get(id);
    if(id!==first.id) return chunk;
    const altered=chunk.slice();altered[100]^=1;return altered;
  },digest),/частини/);
  await assert.rejects(readAnalysisArtifact(pointer,async id=>id===first.id?
    new Uint8Array(TYPESAFE_PART_MAX+1):data.get(id),digest),/частини/);
  await assert.rejects(readAnalysisArtifact({...pointer,parts:pointer.parts.toReversed()},
    async id=>data.get(id),digest),/контрольна сума аналітики/);
  assert.throws(()=>validateAnalysisPointer({...pointer,size:pointer.size-1}),/індекс/);
  assert.throws(()=>validateAnalysisPointer({...pointer,parts:Array(17).fill(first)}),/індекс/);
  await assert.rejects(readAnalysisArtifact({...pointer,snapshot_sha256:'d'.repeat(64)},async id=>data.get(id),digest),/іншу версію/);
});

test('validated archive reads complete while a partitioned TypeSafe read is still blocked',async t=>{
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location={protocol:'https:',hostname:'fixture.invalid'};
  const drive=await import('./drive.mjs');
  const {pointer,data}=await split();
  let block,started; let assessmentFinished=false;
  const gated=new Promise(r=>block=r), fetchingPart=new Promise(r=>started=r);
  t.after(()=>{block();drive.clearSession();});
  t.mock.method(globalThis,'fetch',async url=>{
    const {pathname}=new URL(url);
    if(pathname==='/api/auth/login')return Response.json({authenticated:true,username:'fixture',session_token:'fixture',expires_in:3600});
    if(pathname==='/api/auth/logout')return Response.json({authenticated:false});
    if(pathname==='/api/drive/named/typesafe-catalog.json')return Response.json({file:{id:'fixture_typesafe_pointer'}});
    if(pathname==='/api/drive/score-page')return Response.json({files:[]});
    if(pathname==='/api/drive/named/live-feed.json')return Response.json({file:null});
    if(pathname==='/api/drive/file/fixture_typesafe_pointer/media')return Response.json(pointer);
    const id=pathname.split('/')[4];
    if(id===pointer.parts[0].id){started();await gated;}
    if(data.has(id))return new Response(data.get(id));
    assert.fail(pathname);
  });
  await drive.passwordSignIn('fixture','fixture');
  const base={items:[{id:'fixture-post',text:'fixture',files:[],platform:'rss'}],packages:[],snapshot_sha256};
  const reading=drive.readAnalysis(base).then(value=>{assessmentFinished=true;return value;});
  void reading.catch(()=>{});
  await fetchingPart;
  try {
    assert.equal(await drive.readArchive(Promise.resolve(base)),base);
    assert.equal(assessmentFinished,false);
  } finally {block();}
  const parsed=await reading;
  assert.deepEqual(parsed.reports,current.reports);
});
