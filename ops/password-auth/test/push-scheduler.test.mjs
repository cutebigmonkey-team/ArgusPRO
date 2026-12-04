import test from 'node:test';
import assert from 'node:assert/strict';
import worker from '../src/worker.mjs';
import {createPushCoordinator, scheduledPush} from '../src/push-scheduler.mjs';

const anchor='https://argus-push.internal/stage';
const request=(url=anchor,body)=>new Request(url,{method:'POST',body});
function fixture(flags={}){
  const env={AUTH_DB:{},...flags};let now=1796385660000;
  let alarmAt=null, phases=[], pending=false, deliveries=0, transportCalls=0;
  const values=new Map();
  const storage={getAlarm:async()=>alarmAt,setAlarm:async at=>{alarmAt=at;},
    deleteAlarm:async()=>{alarmAt=null;},get:async k=>values.get(k),put:async entries=>{
      for(const [k,v] of Object.entries(entries)) values.set(k,v);
    },delete:async keys=>{for(const k of keys)values.delete(k);}};
  const repo={async claimNext(){
      if(!pending)return null;pending=false;
      return {event_id:'telegram:fixture/1',endpoint_id:'mock-endpoint',expires_at:Math.floor(now/1000)+100,
        enqueued_at:Math.floor(now/1000)-2,attempt:1,device:{endpoint:'https://web.push.apple.com/fixture',p256dh:'mock',auth:'mock',language:'en'}};
    },async settle(_job,result){assert.equal(result,'accepted');deliveries++;},
    async nextDue(){return pending?Math.floor(now/1000):null;}};
  const actions={stage:async()=>{phases.push('stage');pending=true;return {status:'staged',pages:1};},
    transport:async()=>{transportCalls++;return {ready:async()=>true,deliver:async()=>{phases.push('fake');return 201;}};},
    makeStore:()=>repo,clock:()=>now};
  const coordinator=createPushCoordinator(storage,env,actions);
  env.ARGUS_PUSH_COORDINATOR={idFromName(name){assert.equal(name,'argus-private-push-v1');return 'binding-only';},
    get(id){assert.equal(id,'binding-only');return {fetch:(u,o)=>coordinator.fetch(new Request(u,o))};}};
  return {env,coordinator,storage,phases,actions,deliveries:()=>deliveries,transportCalls:()=>transportCalls,
    advance:(v)=>{now+=v;}};
}

test('scheduled Worker stays disabled without opt-in; a wrong internal URL never stages',async()=>{
  const f=fixture();
  await worker.scheduled({},f.env);
  assert.deepEqual(await scheduledPush(f.env),{status:'disabled'});
  assert.equal((await f.coordinator.fetch(request('https://argus-push.internal/flush'))).status,404);
  assert.equal((await f.coordinator.fetch(request(anchor,'unexpected'))).status,404);
  assert.deepEqual(f.phases,[]);
  assert.equal(f.transportCalls(),0);
});

test('stage-only scheduler never configures a transport or arms a send wake',async()=>{
  const f=fixture({ARGUS_PUSH_ARCHIVE_STAGING:'1'});
  await worker.scheduled({},f.env);
  assert.deepEqual(f.phases,['stage']);
  assert.equal(await f.storage.getAlarm(),null);
  // A persisted alarm from an earlier rollout must not retain send authority.
  await f.storage.setAlarm(1);
  assert.deepEqual(await f.coordinator.alarm(),{status:'disabled'});
  assert.equal(await f.storage.getAlarm(),null);
  assert.equal(f.transportCalls(),0);
  assert.equal(f.deliveries(),0);
});

test('both switches wire stage to a bounded alarm, only a fake transport receives one durable job',async()=>{
  const f=fixture({ARGUS_PUSH_ARCHIVE_STAGING:'1',ARGUS_PUSH_SEND_ENABLED:'1'});
  await worker.scheduled({},f.env);
  assert.deepEqual(f.phases,['stage']);
  assert.equal(f.transportCalls(),1);
  assert.notEqual(await f.storage.getAlarm(),null);
  f.advance(2000);
  const result=await f.coordinator.alarm();
  assert.equal(result.accepted,1);
  assert.deepEqual(f.phases,['stage','fake']);
  assert.equal(f.deliveries(),1);
  f.env.ARGUS_PUSH_ARCHIVE_STAGING='0';
  await f.coordinator.alarm();
  assert.equal(await f.storage.getAlarm(),null);
  assert.equal(f.deliveries(),1);
});

test('concurrent private staging requests coalesce behind one write task',async()=>{
  const f=fixture({ARGUS_PUSH_ARCHIVE_STAGING:'1'});
  let release;
  const waiting=new Promise(r=>{release=r;});
  f.actions.stage=async()=>{f.phases.push('slow');await waiting;return {status:'staged',pages:1};};
  // Recreate before accepting requests so injected stage is used.
  const target=createPushCoordinator(f.storage,f.env,f.actions);
  const a=target.fetch(request()),b=target.fetch(request());
  await Promise.resolve();
  assert.deepEqual(f.phases,['slow']);
  release();
  assert.deepEqual(await (await a).json(),{status:'staged',pages:1});
  assert.deepEqual(await (await b).json(),{status:'staged',pages:1});
  assert.deepEqual(f.phases,['slow']);
});

test('canary config is exact-account-only and needs current verified staging and valid private transport',async()=>{
  const {canaryPushSender}=await import('../src/push-scheduler.mjs');
  const base={ARGUS_PUSH_ARCHIVE_STAGING:'1',ARGUS_PUSH_SEND_ENABLED:'1',
    ARGUS_PUSH_CANARY_ENROLLMENT:'1',ARGUS_PUSH_CANARY_ACCOUNT:'franchuk',
    ARGUS_PUSH_ARCHIVE_FOLDER_ID:'private-fixture-folder',ARGUS_DRIVE_FOLDER_ID:'private-fixture-folder',
    ARGUS_PUSH_ARCHIVE_BASELINE_SHA:'1'.repeat(64)};
  const f=fixture(base);
  let phase={status:'baselined',pages:0}, valid=false;
  f.actions.stage=async()=>{if(phase instanceof Error)throw phase;return phase;};
  f.actions.transport=async()=>({ready:async()=>valid,deliver:async()=>assert.fail('send prohibited')});
  let coordinator=createPushCoordinator(f.storage,f.env,f.actions);
  f.env.ARGUS_PUSH_COORDINATOR.get=()=>({fetch:(u,o)=>coordinator.fetch(new Request(u,o))});
  const sender=canaryPushSender(f.env), owner={username:'franchuk'};
  assert.equal(await sender.ready(owner),false);
  await worker.scheduled({},f.env);
  phase={status:'unchanged',pages:0};
  await worker.scheduled({},f.env);
  assert.equal(await sender.ready(owner),false);
  phase={status:'staged',pages:1};
  await worker.scheduled({},f.env);
  assert.equal(await sender.ready(owner),false);
  valid=true;
  assert.equal(await sender.ready(owner),true);
  assert.equal(await sender.ready({username:'another-reader',role:'admin'}),false);
  assert.equal(await sender.ready({...owner,must_change:true}),false);
  coordinator=createPushCoordinator(f.storage,f.env,f.actions);
  assert.equal(await sender.ready(owner),true);
  const publicProbe=await worker.fetch(new Request('https://auth.example/canary-readiness',{method:'POST'}),f.env);
  assert.notEqual(publicProbe.status,200);
  f.advance(180001);
  assert.equal(await sender.ready(owner),false);
  phase={status:'unchanged',pages:0};
  await worker.scheduled({},f.env);
  assert.equal(await sender.ready(owner),true);
  phase=new Error('archive unavailable');
  await scheduledPush(f.env);
  assert.equal(await sender.ready(owner),false);
  f.env.ARGUS_PUSH_CANARY_ACCOUNT='another-reader';
  assert.equal(canaryPushSender(f.env),null);
  f.env.ARGUS_PUSH_CANARY_ACCOUNT='franchuk';
  f.env.ARGUS_PUSH_SEND_ENABLED='0';
  assert.equal(canaryPushSender(f.env),null);
});
