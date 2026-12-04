/** Private Cloudflare event wiring. No public fetch route or client staging. */
import {ACCOUNT} from './d1-store.mjs';
import {createPushAlarm} from './push-alarm.mjs';
import {stagePrivateDrivePushFromEnv} from './push-drive.mjs';
import {D1PushStore} from './push-store.mjs';
import {createWebPushTransport} from './push-transport.mjs';

const PRIVATE_URL='https://argus-push.internal/stage';
const READINESS_URL='https://argus-push.internal/canary-readiness';
const RECEIPT='push_canary_stage_receipt_v1', FRESH_MS=180000;
const NAME='argus-private-push-v1';
const json=(data,status=200)=>Response.json(data,{status,headers:{'Cache-Control':'no-store'}});

function staged(env){
  return env.ARGUS_PUSH_ARCHIVE_STAGING==='1';
}
function sends(env){
  // Disabling either flag also kills an existing Durable Object alarm.
  return staged(env)&&env.ARGUS_PUSH_SEND_ENABLED==='1';
}

function canary(env){
  return sends(env)&&env.ARGUS_PUSH_CANARY_ENROLLMENT==='1'&&env.ARGUS_PUSH_CANARY_ACCOUNT===ACCOUNT;
}
function scope(env){
  return env.ARGUS_PUSH_ARCHIVE_FOLDER_ID===env.ARGUS_DRIVE_FOLDER_ID&&
    /^[A-Za-z0-9_-]{10,200}$/.test(env.ARGUS_PUSH_ARCHIVE_FOLDER_ID||'')&&
    /^[a-f0-9]{64}$/.test(env.ARGUS_PUSH_ARCHIVE_BASELINE_SHA||'')
    ?JSON.stringify([env.ARGUS_PUSH_ARCHIVE_FOLDER_ID,env.ARGUS_PUSH_ARCHIVE_BASELINE_SHA]):null;
}
export function canaryPushSender(env){
  if(!canary(env)||!env.ARGUS_PUSH_COORDINATOR)return null;
  return {
    publicKey:env.ARGUS_PUSH_VAPID_PUBLIC,
    async ready(session){
      if(session?.username!==ACCOUNT||session.must_change||!canary(env))return false;
      const ns=env.ARGUS_PUSH_COORDINATOR;
      const response=await ns.get(ns.idFromName(NAME)).fetch(READINESS_URL,{method:'POST'});
      if(!response.ok){await response.body?.cancel().catch(()=>{});return false;}
      const payload=await response.json();
      return payload?.ready===true;
    },
  };
}

export async function scheduledPush(env){
  if(!staged(env))return {status:'disabled'};
  const namespace=env.ARGUS_PUSH_COORDINATOR;
  if(!namespace)return {status:'unavailable'};
  try{
    const coordinator=namespace.get(namespace.idFromName(NAME));
    const response=await coordinator.fetch(PRIVATE_URL,{method:'POST'});
    // Never log or return a private response body from the scheduled handler.
    await response.body?.cancel().catch(()=>{});
    return {status:response.ok?'checked':'unavailable'};
  }catch{return {status:'unavailable'};}
}

// Construct with fixtures to test the actual event entry and both kill switches
// without exposing credentials or sending Web Push.
export function createPushCoordinator(storage,env,{stage=stagePrivateDrivePushFromEnv,
    transport=createWebPushTransport,makeStore=()=>new D1PushStore(env.AUTH_DB),clock=Date.now}={}){
  let chain=Promise.resolve(), activeAlarm=null, stageFlight=null, senderFlight=null;
  let receiptWritable=true;
  function serial(task){
    const result=chain.then(task,task);
    chain=result.catch(()=>{});
    return result;
  }
  async function senderForSend(){
    if(!senderFlight)senderFlight=Promise.resolve().then(()=>transport({
      publicKey:env.ARGUS_PUSH_VAPID_PUBLIC,privateKey:env.ARGUS_PUSH_VAPID_PRIVATE,
      subject:env.ARGUS_PUSH_VAPID_SUBJECT,clock:()=>Math.floor(clock()/1000),
    })).catch(error=>{senderFlight=null;throw error;});
    return senderFlight;
  }
  async function alarmForSend(){
    if(!activeAlarm)activeAlarm=createPushAlarm({storage,store:makeStore(),
      transport:await senderForSend(),clock});
    return activeAlarm;
  }
  async function refreshReceipt(result){
    const bound=scope(env);
    if(!bound)return;
    const prior=await storage.get(RECEIPT);
    if(result.status==='staged'&&Number.isSafeInteger(result.pages)&&result.pages>0||
        result.status==='unchanged'&&prior?.scope===bound&&prior.verified===true){
      await storage.put({[RECEIPT]:{scope:bound,at:clock(),verified:true}});
    }else await storage.put({[RECEIPT]:{scope:bound,at:null,verified:result.status!=='baselined'&&prior?.scope===bound&&prior.verified===true}});
  }
  async function readiness(){
    const bound=scope(env);
    if(!receiptWritable||!canary(env)||!env.AUTH_DB||!bound)return false;
    const receipt=await storage.get(RECEIPT);
    const age=clock()-receipt?.at;
    if(receipt?.scope!==bound||!Number.isSafeInteger(receipt.at)||age<0||age>FRESH_MS)return false;
    return await (await senderForSend()).ready()===true;
  }
  return {
    async fetch(request){
      if(request.method==='POST'&&request.url===READINESS_URL&&!request.body){
        try{return json({ready:await serial(readiness)});}
        catch{return json({ready:false},503);}
      }
      if(request.method!=='POST'||request.url!==PRIVATE_URL||request.body)
        return json({status:'not_found'},404);
      if(!staged(env))return json({status:'disabled'},503);
      if(!env.AUTH_DB)return json({status:'unavailable'},503);
      if(!stageFlight)stageFlight=serial(async()=>{
        try{
          const work=()=>stage(env,{clock:()=>Math.floor(clock()/1000)});
          // Prepared outbox events in staging-only mode cannot arm a send.
          let alarm=null;
          if(sends(env)){
            try{alarm=await alarmForSend();}
            catch{/* Bad sender configuration must not block private staging. */}
          }
          const result=await (alarm?alarm.stage(work):work());
          receiptWritable=false;
          await refreshReceipt(result);
          receiptWritable=true;
          return {result,status:200};
        }catch{
          receiptWritable=false;
          await refreshReceipt({status:'unavailable'}).then(()=>{receiptWritable=true;}).catch(()=>{});
          return {result:{status:'unavailable'},status:503};
        }
      }).finally(()=>{stageFlight=null;});
      const {result,status}=await stageFlight;
      return json(result,status);
    },
    alarm(){
      return serial(async()=>{
        if(!sends(env)){
          await storage.deleteAlarm();
          return {status:'disabled'};
        }
        if(!env.AUTH_DB)throw new Error('push_alarm_unavailable');
        // createPushAlarm itself handles durable watchdog, leases and backoff.
        return (await alarmForSend()).alarm();
      });
    },
  };
}

// This class has no public Worker route. Only an internal namespace binding
// used by scheduledPush() can reach its fixed staging method.
export class ArgusPushCoordinator {
  constructor(state,env){this.coordinator=createPushCoordinator(state.storage,env);}
  fetch(request){return this.coordinator.fetch(request);}
  alarm(){return this.coordinator.alarm();}
}
