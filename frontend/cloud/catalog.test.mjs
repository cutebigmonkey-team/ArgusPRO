import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {validateCatalog,validateSnapshot,readSnapshotDocument,filterItems,summarize,captureLabel} from './catalog.mjs';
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

test('reads legacy and split snapshots with identical records and verifies every byte',async()=>{
 const snapshot={items,packages:['one']}, raw=Buffer.from(JSON.stringify(snapshot));
 const sha=b=>createHash('sha256').update(b).digest('hex');
 const catalog={format:'argus-drive-catalog-v1',snapshot_id:'manifest_file_id',snapshot_sha256:sha(raw)};
 const files=new Map([[catalog.snapshot_id,raw]]);
 const fetchFile=async(id,limit)=>{const b=files.get(id); assert.ok(b.length<=limit);return b;};
 assert.deepEqual(await readSnapshotDocument(catalog,fetchFile,sha),snapshot);
 const cut=raw.indexOf(Buffer.from('П'))+1;
 const parts=[raw.subarray(0,cut),raw.subarray(cut)].map((bytes,i)=>{
   const id='part_file_id_'+i;files.set(id,bytes);return {id,size:bytes.length,sha256:sha(bytes)};
 });
 const m={format:'argus-json-parts-v1',size:raw.length,sha256:sha(raw),parts};
 const manifest=Buffer.from(JSON.stringify(m));
 files.set(catalog.snapshot_id,manifest);catalog.snapshot_manifest_sha256=sha(manifest);
 assert.deepEqual(await readSnapshotDocument(catalog,fetchFile,sha),snapshot);
 files.set(parts[0].id,Buffer.alloc(parts[0].size));
 await assert.rejects(readSnapshotDocument(catalog,fetchFile,sha));
 const oversized=Buffer.from(JSON.stringify({...m,size:2**31}));
 files.set(catalog.snapshot_id,oversized);catalog.snapshot_manifest_sha256=sha(oversized);
 await assert.rejects(readSnapshotDocument(catalog,fetchFile,sha));
});
