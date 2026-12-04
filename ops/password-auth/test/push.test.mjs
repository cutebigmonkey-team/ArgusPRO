import test from 'node:test';
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
import {createHandler} from '../src/handler.mjs';
import {createPushApi,canonicalPushEndpoint} from '../src/push-api.mjs';
import {D1PushStore,endpointId} from '../src/push-store.mjs';
import {createPushAlarm} from '../src/push-alarm.mjs';
import {createHash} from 'node:crypto';
import {stageArchivePush,journalCursor} from '../src/push-journal.mjs';
import {createPushDispatcher} from '../src/push-dispatch.mjs';

const origin='https://app.example.test';
const endpoint='https://web.push.apple.com/fixture-token_x';
const now=Date.UTC(2026,11,3,15)/1000;
const pk=Buffer.from(await crypto.subtle.exportKey('raw',(await crypto.subtle.generateKey(
  {name:'ECDH',namedCurve:'P-256'},true,['deriveBits'],
)).publicKey)).toString('base64url');
const sub=(target=endpoint)=>({subscription:{endpoint:target,expirationTime:null,
  keys:{p256dh:pk,auth:Buffer.alloc(16,3).toString('base64url')}},language:'uk'});
function fixture({enabled=true}={}) {
  const db=new DatabaseSync(':memory:');
  for(const name of ['001_auth.sql','002_web_push.sql','003_web_push_dispatch.sql','004_push_archive_cursor.sql'])db.exec(readFileSync(new URL('../migrations/'+name,import.meta.url),'utf8'));
  db.exec(`INSERT INTO auth_users(username,display,enabled,version,created_at) VALUES
    ('first','First',1,1,1),('second','Second',1,1,1),('expired','Expired',1,1,1)`);
  const bind=(statement,args)=>({first:async()=>statement.get(...args),run:async()=>({meta:statement.run(...args)})});
  const repo=new D1PushStore({prepare(sql){const st=db.prepare(sql);return {bind:(...args)=>bind(st,args)};},
    async batch(steps){
      db.exec('BEGIN');try{const results=[];for(const step of steps)results.push(await step.run());db.exec('COMMIT');return results;}
      catch(error){db.exec('ROLLBACK');throw error;}
    }});
  const records={
    a:{username:'first',version:1,expires:Math.floor(Date.now()/1000)+600},
    b:{username:'second',version:1,expires:Math.floor(Date.now()/1000)+600},
    weak:{username:'first',version:1,must_change:true,expires:Math.floor(Date.now()/1000)+600},
    expired:{username:'expired',version:1,expires:1},
  };
  const handler=createHandler({store:{getSessionAsync:async token=>records[token],
    activeAsync:async record=>db.prepare('SELECT enabled FROM auth_users WHERE username=?').get(record.username).enabled===1,
    deleteSessionAsync:async()=>{}},allowedOrigins:[origin],
    push:createPushApi({store:repo, sender:enabled?{publicKey:pk,ready:async()=>true}:null, clock:()=>now}),
  });
  const request=async(path,{body,token='a',from=origin,type='application/json',cookie}={})=>{
    const headers={Origin:from,'Content-Type':type};
    if(token)headers.Authorization='Bearer '+token;
    if(cookie)headers.Cookie=cookie;
    const r=await handler(new Request('https://worker.example.test/api/push/'+path,
      {method:path==='config'?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body)}));
    return {status:r.status,cache:r.headers.get('cache-control'),data:await r.json()};
  };
  return {db,repo,request};
}

test('canonical browser push endpoints are HTTPS on narrowly allowed public vendors and paths',()=>{
  for(const valid of [endpoint,'https://updates.push.services.mozilla.com/wpush/v2/xyz_aa','https://fcm.googleapis.com/fcm/send/a:B']) {
    assert.equal(canonicalPushEndpoint(valid),valid);
  }
  for(const bad of ['https://127.0.0.1/x','https://[::1]/x','https://10.0.0.1/x',
    'https://fcm.googleapis.com.evil.test/wp/a','https://fcm.googleapis.com:444/wp/a',
    'https://fcm.googleapis.com:443/wp/a','https://u@fcm.googleapis.com/wp/a','https://fcm.googleapis.com/wp/a#x',
    'http://web.push.apple.com/a','https://web.push.apple.com/a?next=http://127.0.0.1','https://fcm.googleapis.com/x',
    'https://web.push.apple.com/a/../b','https://web.push.apple.com/a/%2fabc']) assert.equal(canonicalPushEndpoint(bad),null,bad);
});
test('auth endpoint never advertises readiness without the sender and always checks explicit session and origin',async()=>{
  const f=fixture({enabled:false});
  assert.deepEqual(await f.request('config'),{status:200,cache:'no-store',data:{ready:false}});
  assert.equal((await f.request('subscribe',{body:sub()})).status,503);
  assert.equal((await f.request('config',{token:'expired'})).status,401);
  assert.equal((await f.request('config',{token:'weak'})).status,403);
  assert.equal((await f.request('config',{token:null,cookie:'argus_password_session=a'})).status,401);
  assert.equal((await f.request('config',{from:'https://untrusted.test'})).status,403);
});
test('device registry validates keys and content, is principal-scoped, rate- and device-capped and idempotently revokes',async()=>{
  const f=fixture();
  assert.deepEqual((await f.request('config')).data,{ready:true,public_key:pk});
  assert.equal((await f.request('subscribe',{body:sub('https://127.0.0.1/x')})).status,400);
  assert.equal((await f.request('subscribe',{body:{x:'a'.repeat(5000)}})).status,413);
  assert.equal((await f.request('subscribe',{body:sub(),type:'text/plain'})).status,415);
  assert.equal((await f.request('subscribe',{body:sub()})).data.active,true);
  assert.equal((await f.request('subscribe',{body:sub(),token:'b'})).status,409);
  assert.equal((await f.request('status',{body:{endpoint},token:'b'})).data.active,false);
  assert.equal((await f.request('unsubscribe',{body:{endpoint},token:'b'})).data.active,false);
  assert.equal((await f.request('status',{body:{endpoint}})).data.active,true);
  const invalidKey=sub();invalidKey.subscription.keys.p256dh='A'.repeat(87);
  assert.equal((await f.request('subscribe',{body:invalidKey})).status,400);
  for(let i=0;i<7;i++)assert.equal((await f.request('subscribe',{body:sub(endpoint+i)})).data.active,true);
  assert.equal((await f.request('subscribe',{body:sub(endpoint+'other')})).status,409);
  assert.equal((await f.request('unsubscribe',{body:{endpoint}})).data.active,false);
  assert.equal((await f.request('unsubscribe',{body:{endpoint}})).data.active,false);
  assert.equal((await f.request('status',{body:{endpoint}})).data.active,false);
  let blocked=0;
  for(let i=0;i<25;i++)if((await f.request('config')).status===429)blocked++;
  assert.ok(blocked>0);
});
test('outbox queues only verified recent new posts, deduplicates per device and excludes prior/reactivated/disabled accounts',async()=>{
  const f=fixture();
  await f.request('subscribe',{body:sub()});
  await f.request('subscribe',{body:sub(endpoint+'two'),token:'b'});
  const event={id:'a'.repeat(64),archiveVerified:true,isNew:true,backfill:false,sample:false,verifiedAt:now+1};
  for(const bad of [{archiveVerified:false},{backfill:true},{isNew:false},{sample:true},{verifiedAt:now-601},
    {verifiedAt:now+3},{id:'not-a-stable-id'}]){
    assert.equal(await f.repo.enqueueVerifiedPost({...event,...bad},now+2),0);
  }
  assert.equal(await f.repo.enqueueVerifiedPost({...event,verifiedAt:now},now+2),0);
  assert.equal(await f.repo.enqueueVerifiedPost(event,now+2),2);
  assert.equal(await f.repo.enqueueVerifiedPost(event,now+2),0);
  assert.equal(f.db.prepare('SELECT count(*) AS n FROM push_outbox').get().n,2);
  await f.request('unsubscribe',{body:{endpoint}});
  f.db.exec("UPDATE auth_users SET enabled=0 WHERE username='second'");
  assert.equal(await f.repo.enqueueVerifiedPost({...event,id:'b'.repeat(64)},now+3),0);
  await f.repo.prune(now+2*86400);
  assert.equal(f.db.prepare('SELECT count(*) AS n FROM push_outbox').get().n,0);
});

test('dispatcher keeps durable acceptance receipts, retries within lease, and retires gone subscriptions',async()=>{
  const f=fixture();
  await f.request('subscribe',{body:sub()});
  const event={id:'c'.repeat(64),archiveVerified:true,isNew:true,backfill:false,sample:false,verifiedAt:now+1};
  await f.repo.enqueueVerifiedPost(event,now+1);
  let time=now+2, seq=0;
  const drainAbsent=createPushDispatcher({store:f.repo,clock:()=>time});
  assert.equal((await drainAbsent()).ready,false);
  assert.equal(f.db.prepare('SELECT attempt FROM push_outbox').get().attempt,0);
  const calls=[], responses=[503,201,410];
  const drain=createPushDispatcher({store:f.repo,clock:()=>time,claim:()=>String(++seq),
    transport:{ready:async()=>true, async deliver(job){calls.push(job);return responses.shift();}}});
  assert.equal((await drain()).retry,1);
  assert.equal((await drain()).attempted,0,'retry cannot run before backoff');
  time+=15;
  assert.equal((await drain()).accepted,1);
  assert.equal((await drain()).attempted,0,'accepted event cannot be delivered again');
  assert.equal(await f.repo.enqueueVerifiedPost(event,time),0,'accepted receipt still deduplicates');
  assert.equal(calls[0].topic,(await endpointId(event.id)).slice(0,32));assert.equal(calls[0].ttl,299);
  assert.deepEqual(JSON.parse(calls[0].payload),{version:1,type:'verified_post',id:event.id,language:'uk'});
  assert.equal(await f.repo.enqueueVerifiedPost({...event,id:'d'.repeat(64),verifiedAt:time},time),1);
  assert.equal((await drain()).gone,1);
  assert.equal(await f.repo.status({username:'first',version:1},await endpointId(endpoint),time),false);
});
test('the dispatcher rechecks destinations and only one runner can hold a delivery lease',async()=>{
  const f=fixture();
  const other='https://192.0.2.5/blocked';
  const device={id:await endpointId(other),endpoint:other,p256dh:pk,auth:'fixture',language:'uk',expires:now+1000};
  await f.repo.subscribe({username:'first',version:1},device,now);
  const event={id:'e'.repeat(64),archiveVerified:true,isNew:true,backfill:false,sample:false,verifiedAt:now+1};
  await f.repo.enqueueVerifiedPost(event,now+1);
  const holder=await f.repo.claimNext('one',now+2);
  assert.equal(holder.claim,'one');assert.equal(await f.repo.claimNext('two',now+2),null);
  let sends=0;
  const drain=createPushDispatcher({store:f.repo,clock:()=>now+62,
    transport:{ready:async()=>true, async deliver(){++sends;return 201;}}});
  assert.equal((await drain()).abandoned,1);
  assert.equal(sends,0);
});

test('verified multi-page replay stages only local first insertions, keeps its checkpoint on corruption and survives retries',async()=>{
  const f=fixture();
  await f.request('subscribe',{body:sub()});
  let head=null, corrupted=null, receiptMissing=null;
  const blobs=new Map(), receipts=new Map();
  const post=(id,patch={})=>({id:'telegram:fixture/'+id,sample:false,published_at:new Date(now*1000).toISOString(),...patch});
  const a=post('1'),b=post('2'),edit=post('3'),old=post('4',{published_at:'2026-11-01T00:00:00Z'}),sample=post('5',{sample:true});
  function page(items,newKeys,kind,liveIds=[]){
    const n=(head?.last??0)+1;
    const raw=Buffer.from(JSON.stringify({previous:head,package_id:'verified-package',items,new_keys:newKeys}));
    const sha=createHash('sha256').update(raw).digest('hex');
    head={id:'drive-test-'+n,sha,first:n,last:n+items.length-1};
    blobs.set(head.id,raw);
    receipts.set(sha,{sha,packageId:'verified-package',kind,liveIds,verifiedAt:now+1});
    return head;
  }
  const args={store:f.repo,readHead:async()=>head,
    readPage:async id=>id===corrupted?Buffer.from('wrong bytes'):blobs.get(id),
    readReceipt:async({sha})=>sha===receiptMissing?null:receipts.get(sha),clock:()=>now+3};
  page([post('0')],['telegram:fixture/0'],'history');
  assert.equal((await stageArchivePush(args)).status,'baselined');
  const starting=await f.repo.cursor();
  const first=page([a,edit],[a.id,b.id],'live',[a.id,edit.id]);
  page([b,old,sample],[a.id,b.id,old.id,sample.id],'live',[b.id,old.id,sample.id]);
  const last=page([post('6')],['telegram:fixture/6'],'history');
  corrupted=first.id;
  await assert.rejects(stageArchivePush(args),/checksum/);
  assert.equal(await f.repo.cursor(),starting);
  assert.equal(f.db.prepare('SELECT count(*) AS c FROM push_outbox').get().c,0);
  corrupted=null;
  receiptMissing=first.sha;
  await assert.rejects(stageArchivePush(args),/provenance/);
  assert.equal(await f.repo.cursor(),starting);
  receiptMissing=null;
  // Simulate rollback if cursor update fails after staging the events.
  f.db.exec("CREATE TRIGGER fail_cursor BEFORE UPDATE ON push_archive_cursor BEGIN SELECT RAISE(ABORT, 'forced rollback'); END;");
  await assert.rejects(stageArchivePush(args),/forced rollback/);
  assert.equal(f.db.prepare('SELECT count(*) AS c FROM push_outbox').get().c,0);
  assert.equal(await f.repo.cursor(),starting);
  f.db.exec('DROP TRIGGER fail_cursor');
  assert.deepEqual(await stageArchivePush(args),{status:'staged',pages:3});
  assert.equal(await f.repo.cursor(),journalCursor(last));
  assert.deepEqual(f.db.prepare('SELECT event_id FROM push_outbox ORDER BY event_id').all().map(r=>r.event_id),[a.id,b.id]);
  assert.equal((await stageArchivePush(args)).status,'unchanged');
  assert.equal(await f.repo.stagePage({before:starting,after:journalCursor(first),events:[{id:edit.id,verifiedAt:now+1}]},now+3),false);
  assert.equal(f.db.prepare('SELECT count(*) AS c FROM push_outbox').get().c,2);
});

test('private alarm drains a 52-delivery burst in bounded batches after restart, pause and retry',async()=>{
  const f=fixture();
  await f.request('subscribe',{body:sub()});
  await f.request('subscribe',{body:sub(endpoint+'two'),token:'b'});
  let ms=(now+2)*1000;
  let alarmAt=null,pauseWrites=false,storeOps=0,providerOps=0;
  const durable=new Map();
  const storage={
    async get(k){return durable.get(k);},
    async put(values){for(const [k,v] of Object.entries(values))durable.set(k,v);},
    async delete(keys){for(const k of keys)durable.delete(k);},
    async getAlarm(){return alarmAt;},async setAlarm(at){alarmAt=at;},async deleteAlarm(){alarmAt=null;},
  };
  const make=()=>createPushAlarm({clock:()=>ms,storage,store:{
    async nextDue(at){storeOps++;return f.repo.nextDue(at);},
    async claimNext(id,at){
      storeOps+=2;
      if(pauseWrites)throw Object.assign(new Error('Quota'),{code:'D1_DAILY_QUOTA_EXCEEDED'});
      return f.repo.claimNext(id,at);
    },
    async settle(...args){storeOps++;return f.repo.settle(...args);},
  },transport});
  let retryOnce=true;
  const accepted=new Set();
  const transport={ready:async()=>true,async deliver({subscription,payload}){
    providerOps++;
    if(retryOnce){retryOnce=false;return 503;}
    const key=subscription.endpoint+' '+JSON.parse(payload).id;
    assert.ok(!accepted.has(key));
    accepted.add(key);
    return 201;
  }};
  const events=Array.from({length:26},(_,i)=>({id:'telegram:burst/'+i,verifiedAt:now+1}));
  const count=()=>f.db.prepare('SELECT count(*) AS c FROM push_outbox').get().c;
  const staged=make();
  await f.repo.baseline('');
  assert.equal(await staged.stage(()=>f.repo.stagePage({before:'',after:'new-head',events},now+2)),true);
  assert.equal(count(),52);
  assert.equal(await f.repo.cursor(),'new-head');
  assert.equal(alarmAt,ms+1000);
  ms=alarmAt;alarmAt=null;
  let invocation=make();
  const first=await invocation.alarm();
  assert.equal(first.attempted,8);
  assert.equal(first.retry,1);
  assert.ok(storeOps+providerOps<50);
  // An ordinary availability failure never advances the archive cursor or
  // deletes queued work. Model the D1 daily-quota response separately.
  ms=alarmAt;alarmAt=null;pauseWrites=true;
  assert.equal((await invocation.alarm()).status,'daily_quota');
  assert.equal(alarmAt%86400000,15000);
  const pausedUntil=alarmAt;
  await invocation.wake();
  assert.equal(alarmAt,pausedUntil);
  assert.equal(count(),52);
  assert.equal(await f.repo.cursor(),'new-head');
  // An operator can separately retry a transient outage before TTL
  // expires. Daily exhaustion beyond TTL intentionally does not send
  // stale alerts. Return to the pre-quota fixture to exercise continuity.
  assert.equal(await f.repo.nextDue(Math.floor(pausedUntil/1000)),null);
  durable.clear();pauseWrites=false;
  alarmAt=ms+1000;
  for(let turns=0;alarmAt!==null;turns++){
    assert.ok(turns<12);
    ms=alarmAt;alarmAt=null;storeOps=0;providerOps=0;
    invocation=make();
    const stats=await invocation.alarm();
    assert.equal(stats.status,'checked');
    assert.ok(stats.attempted<=8);
    assert.ok(storeOps+providerOps<50);
  }
  assert.equal(accepted.size,52);
  assert.equal(f.db.prepare("SELECT count(*) AS c FROM push_outbox WHERE settled='accepted'").get().c,52);
});

test('a restart preserves an unacknowledged delivery until its lease expires',async()=>{
  const f=fixture();
  await f.request('subscribe',{body:sub()});
  await f.repo.baseline('');
  const event={id:'telegram:fixture/99',verifiedAt:now+1};
  await f.repo.stagePage({before:'',after:'second',events:[event]},now+2);
  const original=await f.repo.claimNext('old-runtime',now+3);
  assert.equal(original.event_id,event.id);
  assert.equal(await f.repo.nextDue(now+4),now+63);
  let calls=0;
  const transport={ready:async()=>true,async deliver(){calls++;return 201;}};
  const restarted=createPushDispatcher({store:f.repo,transport,clock:()=>now+63});
  assert.equal((await restarted()).accepted,1);
  assert.equal(calls,1);
  await f.repo.settle(original,'abandoned',now+64);
  assert.equal(f.db.prepare('SELECT settled FROM push_outbox').get().settled,'accepted');
});
