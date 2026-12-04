import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {DatabaseSync} from 'node:sqlite';
import {stagePrivateDrivePushFromEnv} from '../src/push-drive.mjs';
import {journalCursor} from '../src/push-journal.mjs';

const NOW=1796385660, FOLDER='fixtureFolder_1234', HEAD_ID='protectedHead_1234';
const published_at=new Date((NOW-2)*1000).toISOString();
const post=(suffix)=>({id:'telegram:fixture/'+suffix,sample:false,published_at});
let runs=0;
function fixture(t) {
  const db=new DatabaseSync(':memory:');t.after(()=>db.close());
  for(const name of ['001_auth.sql','002_web_push.sql','003_web_push_dispatch.sql','004_push_archive_cursor.sql'])
    db.exec(readFileSync(new URL('../migrations/'+name,import.meta.url),'utf8'));
  db.exec("INSERT INTO auth_users(username,display,enabled,version,created_at) VALUES ('fixture','Fixture',1,1,1)");
  db.exec("INSERT INTO push_devices(endpoint_id,owner,owner_version,endpoint,p256dh,auth,language,registered_at,expires_at) VALUES ('device','fixture',1,'https://web.push.apple.com/fixture','p','a','uk',1,9999999999)");
  const env={ARGUS_PUSH_ARCHIVE_STAGING:'1',ARGUS_PUSH_ARCHIVE_FOLDER_ID:FOLDER,ARGUS_DRIVE_FOLDER_ID:FOLDER,
      ARGUS_DRIVE_OAUTH:JSON.stringify({client_id:'fixture'+(++runs),client_secret:'mock',refresh_token:'mock'}),
      AUTH_DB:{prepare(sql){const stmt=db.prepare(sql);return {bind:(...args)=>({
          first:async()=>stmt.get(...args),run:async()=>({meta:stmt.run(...args)}),
        })};},async batch(steps){
          db.exec('BEGIN');try{const results=[];for(const item of steps)results.push(await item.run());
            db.exec('COMMIT');return results;}catch(error){db.exec('ROLLBACK');throw error;}
        }}};
  const fileByName=new Map(), body=new Map();
  const reads=[];
  let head=null,serial=1;
  t.mock.method(globalThis,'fetch',async(input,options)=>{
    const u=new URL(input);
    if(u.origin==='https://oauth2.googleapis.com')return Response.json({access_token:'fixture',expires_in:3600});
    assert.equal(u.origin,'https://www.googleapis.com','unexpected egress');
    assert.equal(options.headers.Authorization,'Bearer fixture');
    if(u.pathname==='/drive/v3/files/'+FOLDER && !u.searchParams.has('alt'))
      return Response.json({id:FOLDER,mimeType:'application/vnd.google-apps.folder',trashed:false});
    if(u.pathname==='/drive/v3/files'){
      const match=u.searchParams.get('q')?.match(new RegExp("^'"+FOLDER+"' in parents and trashed=false and name='([a-z0-9.-]+)'$"));
      assert.ok(match,'name resolution must remain scoped to the private folder');
      const id=fileByName.get(match[1]);
      return Response.json({files:id?[{id,name:match[1],mimeType:'application/json'}]:[]});
    }
    assert.equal(u.searchParams.get('alt'),'media');
    const id=u.pathname.split('/').pop();
    reads.push(id);
    if(id===HEAD_ID)return Response.json(head);
    return body.get(id)?.()||new Response('',{status:404});
  });
  function page(previous,items,provenance={version:1,kind:'live',authored_at:NOW-1,live_ids:items.map(p=>p.id)}){
    const first=(previous?.last||0)+1;
    const value={previous,package_id:'fixture-package-'+serial,items,new_keys:items.map(x=>x.id),
                 push_provenance:provenance};
    const raw=JSON.stringify(value);
    const sha=createHash('sha256').update(raw).digest('hex'), id='fixturePage_'+String(serial++).padStart(6,'0');
    fileByName.set('live-'+sha+'.json',id);body.set(id,()=>new Response(raw));
    return {id,sha,first,last:first+items.length-1};
  }
  function setHead(value){head=value;fileByName.set('live-feed.json',HEAD_ID);}
  const run=()=>stagePrivateDrivePushFromEnv(env,{clock:()=>NOW});
  const cursor=()=>db.prepare('SELECT descriptor FROM push_archive_cursor').get()?.descriptor??null;
  const events=()=>db.prepare('SELECT event_id FROM push_outbox ORDER BY event_id').all().map(r=>r.event_id);
  return {env,db,reads,fileByName,body,run,page,setHead,cursor,events};
}

test('private archive entry requires an explicit correct HEAD digest and enqueues nothing on baseline',async t=>{
  const f=fixture(t);
  const head=f.page(null,[post(1)]);f.setHead(head);
  await assert.rejects(f.run(),/baseline_required/);
  f.env.ARGUS_PUSH_ARCHIVE_BASELINE_SHA='a'.repeat(64);
  await assert.rejects(f.run(),/baseline_mismatch/);
  assert.equal(f.cursor(),null);
  f.env.ARGUS_PUSH_ARCHIVE_BASELINE_SHA=head.sha;
  assert.deepEqual(await f.run(),{status:'baselined',pages:0});
  assert.equal(f.cursor(),journalCursor(head));assert.deepEqual(f.events(),[]);
  assert.deepEqual(await f.run(),{status:'unchanged',pages:0});
});

test('scope mismatch, checksum, unknown provenance and ancestry gaps cannot advance durable cursor',async t=>{
  const f=fixture(t);
  const base=f.page(null,[post(1)]);f.setHead(base);
  f.env.ARGUS_PUSH_ARCHIVE_BASELINE_SHA=base.sha;
  const original=f.env.ARGUS_PUSH_ARCHIVE_FOLDER_ID;
  f.env.ARGUS_PUSH_ARCHIVE_FOLDER_ID='anotherFolder_123';
  await assert.rejects(f.run(),/wrong_scope/);assert.equal(f.reads.length,0);
  f.env.ARGUS_PUSH_ARCHIVE_FOLDER_ID=original;
  await f.run();
  const live=f.page(base,[post(2)]);
  const legacy=f.page(live,[post(3)],null);f.setHead(legacy);
  await assert.rejects(f.run(),/unknown_provenance/);
  assert.equal(f.cursor(),journalCursor(base));assert.deepEqual(f.events(),[]);
  const alternate=f.page(null,[post(4)]);
  f.setHead(f.page(alternate,[post(5)]));
  await assert.rejects(f.run(),/checkpoint_gap/);
  f.setHead(live);
  f.fileByName.set('live-'+live.sha+'.json',alternate.id);
  await assert.rejects(f.run(),/file_scope/);assert.deepEqual(f.events(),[]);
  f.fileByName.set('live-'+live.sha+'.json',live.id);
  const saved=f.body.get(live.id);
  f.body.set(live.id,()=>new Response('hash mismatch'));
  await assert.rejects(f.run(),/checksum/);assert.equal(f.cursor(),journalCursor(base));
  f.body.set(live.id,saved);
  const history=f.page(live,[post(6)],{version:1,kind:'history',authored_at:null,live_ids:[]});
  f.setHead(history);
  assert.deepEqual(await f.run(),{status:'staged',pages:2});
  assert.deepEqual(f.events(),['telegram:fixture/2']);
  assert.deepEqual(await f.run(),{status:'unchanged',pages:0});
});

test('disabled path needs no credential or binding; oversized unknown-length response is canceled at 4 MiB',async t=>{
  assert.deepEqual(await stagePrivateDrivePushFromEnv({}),{status:'disabled',pages:0});
  const f=fixture(t);const base=f.page(null,[post(1)]);f.setHead(base);
  f.env.ARGUS_PUSH_ARCHIVE_BASELINE_SHA=base.sha;
  let chunks=0,cancelled=false;
  f.body.set(base.id,()=>new Response(new ReadableStream({
    pull(controller){chunks++;controller.enqueue(new Uint8Array(1024*1024));},
    cancel(){cancelled=true;},
  })));
  await assert.rejects(f.run(),/too_large/);
  assert.equal(f.cursor(),null);assert.ok(cancelled);assert.ok(chunks<=6);
});
