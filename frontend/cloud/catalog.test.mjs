import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {validateCatalog,validateSnapshot,filterItems,summarize,captureLabel,readSnapshot} from './catalog.mjs';
const file={sha256:'a'.repeat(64),drive_id:'valid_file_123',size:10,name:'file.png'};
const items=[{id:'one',text:'Перевірка новини',platform:'rss',sample:false,observed_at:'2026-10-29T00:00:00Z',files:[file]},
 {id:'two',text:'Тестовий матеріал',platform:'tool-demo',sample:true,files:[file]}];
test('search previews cannot be labelled as collected public cards',()=>{
 assert.match(captureLabel({capture_mode:'search_preview',text_may_be_truncated:true}),/Лише пошукове прев’ю/);
 assert.equal(captureLabel({capture_mode:'visible_public_card',text_may_be_truncated:true}), '');
 assert.equal(captureLabel({}), '');
});

test('filters search, platform and sample data',()=>{
 assert.equal(filterItems(items,'НОВИНИ').length,1);
 assert.equal(filterItems(items,'','rss').length,1);
 assert.equal(filterItems(items,'','','production')[0].id,'one');
 assert.equal(filterItems(items,'','','demo')[0].id,'two');
});
test('analytics deduplicates shared media',()=>{
 const s=summarize(items);assert.equal(s.media,1);assert.equal(s.bytes,10);assert.equal(s.posts,2);assert.equal(s.sources,2);
});
test('catalog and snapshot fail closed on invalid metadata',()=>{
 assert.throws(()=>validateCatalog({format:'wrong'}));
 assert.throws(()=>validateCatalog({format:'argus-drive-catalog-v1',snapshot_id:'https://evil.test/',snapshot_sha256:'a'.repeat(64)}));
 assert.throws(()=>validateSnapshot({items:[items[0],items[0]],packages:[]}));
 assert.throws(()=>validateSnapshot({items:[{...items[0],files:[{...file,drive_id:'bad'}]}],packages:[]}));
 assert.equal(validateSnapshot({items,packages:[]}).items.length,2);
});

test('v1 and partitioned snapshots have identical posts and reject corrupted parts',async()=>{
 const snapshot={items,packages:['first']};
 const bytes=Buffer.from(JSON.stringify(snapshot));
 const sha=buffer=>createHash('sha256').update(buffer).digest('hex');
 const split=bytes.indexOf(Buffer.from('П'))+1;
 const chunks=[bytes.subarray(0,split),bytes.subarray(split)];
 const parts=chunks.map((chunk,i)=>({id:'archive_part_'+i,sha256:sha(chunk),size:chunk.length}));
 const catalog={format:'argus-drive-catalog-v2',snapshot_sha256:sha(bytes),snapshot_parts:parts,posts:2,packages:1};
 const read=async id=>chunks[parts.findIndex(p=>p.id===id)];
 assert.deepEqual(await readSnapshot(catalog,read,sha),snapshot);
 assert.deepEqual(await readSnapshot({format:'argus-drive-catalog-v1',snapshot_sha256:sha(bytes),snapshot_id:'archive_legacy_id'},async()=>bytes,sha),snapshot);
 await assert.rejects(readSnapshot({...catalog,posts:3},read,sha));
 await assert.rejects(readSnapshot({...catalog,snapshot_sha256:'0'.repeat(64)},read,sha));
 await assert.rejects(readSnapshot({...catalog,snapshot_parts:Array(17).fill(parts[0])},read,sha));
 await assert.rejects(readSnapshot(catalog,async id=>Buffer.alloc((await read(id)).length),sha));
});

test('archive row count is independent of the verified byte budget',()=>{
 const rows=Array.from({length:50001},(_,i)=>({...items[0],id:String(i)}));
 assert.equal(validateSnapshot({items:rows,packages:[]}).items.length,50001);
 const part={id:'archive_part_0',sha256:'a'.repeat(64),size:100};
 assert.equal(validateCatalog({format:'argus-drive-catalog-v2',snapshot_sha256:part.sha256,
   snapshot_parts:[part],posts:rows.length,packages:0}).posts,50001);
});

let resumeFixture=0;
async function resumableArchive(t) {
 globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{authBaseUrl:'https://auth.fixture.invalid'}};
 globalThis.location={protocol:'https:',hostname:'fixture.invalid'};
 const drive=await import('./drive.mjs?archive-resume-fixture='+(++resumeFixture));
 const fixture={reads:Array(6).fill(0),version:0,onPart:null};
 const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
 fixture.setSnapshot=snapshot=>{
  const bytes=Buffer.from(JSON.stringify(snapshot)), size=Math.ceil(bytes.length/6);
  fixture.chunks=Array.from({length:6},(_,i)=>bytes.subarray(i*size,Math.min((i+1)*size,bytes.length)));
  fixture.catalog={format:'argus-drive-catalog-v2',snapshot_sha256:sha(bytes),posts:snapshot.items.length,
   packages:snapshot.packages.length,snapshot_parts:fixture.chunks.map((chunk,i)=>({id:'resume_part_'+i,sha256:sha(chunk),size:chunk.length}))};
  fixture.snapshot=snapshot;fixture.version++;
 };
 fixture.setSnapshot({items,packages:['first']});
 t.mock.method(globalThis,'fetch',async url=>{
  const {pathname}=new URL(url);
  if(pathname==='/api/auth/login')return Response.json({authenticated:true,username:'fixture',session_token:'fixture',expires_in:3600});
  if(pathname==='/api/drive/folder')return Response.json({});
  if(pathname==='/api/drive/named/catalog.json')return Response.json({file:{id:'resume_catalog',version:String(fixture.version)}});
  if(pathname==='/api/drive/file/resume_catalog/media')return Response.json(fixture.catalog);
  const match=pathname.match(/^\/api\/drive\/file\/resume_part_([0-5])\/media$/);
  assert.ok(match,pathname);
  const i=Number(match[1]), count=++fixture.reads[i];
  return new Response(await fixture.onPart?.(i,count) || fixture.chunks[i]);
 });
 await drive.passwordSignIn('fixture','fixture');
 t.after(()=>drive.clearSession());
 return {drive,fixture};
}

test('concurrent archive consumers resume verified parts after separate transient timeouts',async t=>{
 const {drive,fixture}=await resumableArchive(t);
 fixture.onPart=(i,count)=>{
  if((i===2 || i===4) && count===1)throw new DOMException('fixture timeout','AbortError');
 };
 const first=drive.readVerifiedBase(), second=drive.readVerifiedBase();
 assert.equal(first,second,'workspace and report share one base read');
 const failed=await Promise.allSettled([first,second]);
 assert(failed.every(result=>result.status==='rejected' && result.reason.status===408));
 await assert.rejects(drive.readVerifiedBase(),{status:408});
 const complete=await drive.readVerifiedBase();
 assert.deepEqual(complete,{...fixture.snapshot,snapshot_sha256:fixture.catalog.snapshot_sha256});
 assert.deepEqual(fixture.reads,[1,1,2,1,2,1],'each successful part survives both failed attempts');
 assert.equal(await drive.readVerifiedBase(),complete);
 assert.deepEqual(fixture.reads,[1,1,2,1,2,1]);
});

test('resumed archive still rejects corrupt parts and a mismatched complete snapshot',async t=>{
 const {drive,fixture}=await resumableArchive(t);
 fixture.onPart=(i,count)=>i===0 && count===1 ? Buffer.alloc(fixture.chunks[i].length) : null;
 await assert.rejects(drive.readVerifiedBase(),/контрольна сума частини/);
 const expected=fixture.catalog.snapshot_sha256;
 fixture.catalog.snapshot_sha256='0'.repeat(64);
 await assert.rejects(drive.readVerifiedBase(),/контрольна сума індексу/);
 fixture.catalog.snapshot_sha256=expected;
 const complete=await drive.readVerifiedBase();
 assert.deepEqual(complete.items,items);
 assert.deepEqual(fixture.reads,[2,1,1,1,1,1],'corrupt part is retried; verified bytes are reused');
});

test('partial archive bytes are bound to exact catalog parts and cleared across sessions',async t=>{
 const {drive,fixture}=await resumableArchive(t);
 fixture.onPart=i=>{if(i===2)throw new DOMException('fixture timeout','AbortError');};
 await assert.rejects(drive.readVerifiedBase(),{status:408});
 fixture.setSnapshot({items:[{...items[0],id:'new'},items[1]],packages:['first']});
 await assert.rejects(drive.readVerifiedBase(),{status:408});
 assert.deepEqual(fixture.reads,[2,1,2,1,0,0],'same file ID with changed digest must be downloaded again');
 drive.clearSession();
 await drive.passwordSignIn('fixture','fixture');
 fixture.onPart=null;
 assert.deepEqual((await drive.readVerifiedBase()).items,fixture.snapshot.items);
 assert.deepEqual(fixture.reads,[3,2,3,2,1,1],'new session cannot reuse the prior session partial bytes');
});

// Exercise the full Drive consumer with a three-page immutable journal.
const row=id=>({id,platform:'rss',text:id,files:[],observed_at:'2026-12-03T00:00:00Z'});
const base={items:[row('compact')],packages:[]};
const pages=new Map();
let head=null;
for(let n=1;n<=3;n++){
  const bytes=JSON.stringify({items:[row('post'+n)],previous:head,updated_at:'2026-12-03T00:00:00Z'});
  head={id:'retryFixture'+n,first:n,last:n,sha:createHash('sha256').update(bytes).digest('hex')};
  pages.set(n,bytes);
}

async function journalFixture(t,failures){
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location={protocol:'https:',hostname:'fixture.invalid'};
  const drive=await import('./drive.mjs?journal-page-retry');
  drive.clearSession();
  t.after(()=>drive.clearSession());
  const reads=[],progress=[];
  t.mock.method(globalThis,'fetch',async url=>{
    const {pathname}=new URL(url);
    if(pathname==='/api/auth/login')return Response.json({authenticated:true,username:'fixture',session_token:'fixture',expires_in:3600});
    if(pathname==='/api/drive/named/live-feed.json'){
      reads.push('lookup');
      return Response.json({file:{id:'retryHead01'}});
    }
    if(pathname==='/api/drive/file/retryHead01/media'){reads.push('head');return Response.json(head);}
    const n=Number(pathname.match(/^\/api\/drive\/file\/retryFixture([123])\/media$/)?.[1]);
    assert.ok(pages.has(n),pathname);
    reads.push(n);
    if(n===2 && failures.length){
      const failure=failures.shift();
      if(failure==='logout'){
        drive.clearSession();
        await drive.passwordSignIn('next','fixture');
      }
      if(failure==='abort'||failure==='logout')throw new DOMException('Request aborted','AbortError');
      if(failure==='corrupt')return new Response(pages.get(n)+' ');
      return Response.json({error:'fixture'},{status:failure});
    }
    return new Response(pages.get(n));
  });
  await drive.passwordSignIn('fixture','fixture');
  return {drive,reads,progress,read:()=>drive.readArchive(Promise.resolve(base),p=>progress.push(p.verified))};
}

for(const failure of [408,'abort',503]){
  test('full replay retries only the transiently failed page once ('+failure+')',async t=>{
    const {read,reads,progress}=await journalFixture(t,[failure]);
    const result=await read();
    assert.deepEqual(reads,['lookup','head',3,2,2,1]);
    assert.deepEqual(progress,[0,1,2,3]);
    assert.equal(result.liveSequence,3);
    assert.deepEqual(result.items.map(p=>p.id),['compact','post1','post2','post3']);
  });
}

for(const [failures,reason] of [[[408,408],'page_read_http_408'],[[408,'corrupt'],'checksum'],[[503,'corrupt'],'checksum'],[[429],'page_read_http_429'],[[403],'page_read_http_403']]){
  test('full replay keeps verified data after '+failures.join(' then '),async t=>{
    const {read,reads,progress}=await journalFixture(t,[...failures]);
    const result=await read();
    assert.deepEqual(reads,['lookup','head',3,...failures.map(()=>2)]);
    assert.deepEqual(progress,[0,1]);
    assert.equal(result.live_degraded,reason);
    assert.deepEqual(result.items,base.items);
  });
}

for(const failure of [401,'logout']){
  test('full replay never retries across '+failure,async t=>{
    const {read,reads}=await journalFixture(t,[failure]);
    await assert.rejects(read());
    assert.deepEqual(reads,['lookup','head',3,2]);
  });
}

test('bounded tail preview does not retry a timed-out page',async t=>{
  const {drive,reads}=await journalFixture(t,[408]);
  await assert.rejects(drive.readRecentTail(),{status:408});
  assert.deepEqual(reads,['lookup','head',3,2]);
});
