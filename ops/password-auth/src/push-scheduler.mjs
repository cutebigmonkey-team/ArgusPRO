/** Private Cloudflare event wiring. No public fetch route or client staging. */
import {createPushAlarm} from './push-alarm.mjs';
import {stagePrivateDrivePushFromEnv} from './push-drive.mjs';
import {D1PushStore} from './push-store.mjs';
import {createWebPushTransport} from './push-transport.mjs';

const PRIVATE_URL='https://argus-push.internal/stage';
const NAME='argus-private-push-v1';
const json=(data,status=200)=>Response.json(data,{status,headers:{'Cache-Control':'no-store'}});

function staged(env){
  return env.ARGUS_PUSH_ARCHIVE_STAGING==='1';
}
function sends(env){
  // Disabling either flag also kills an existing Durable Object alarm.
  return staged(env)&&env.ARGUS_PUSH_SEND_ENABLED==='1';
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
  let chain=Promise.resolve(), activeAlarm=null, stageFlight=null;
  function serial(task){
    const result=chain.then(task,task);
    chain=result.catch(()=>{});
    return result;
  }
  async function alarmForSend(){
    if(!activeAlarm){
      const sender=await transport({publicKey:env.ARGUS_PUSH_VAPID_PUBLIC,
        privateKey:env.ARGUS_PUSH_VAPID_PRIVATE,subject:env.ARGUS_PUSH_VAPID_SUBJECT,
        clock:()=>Math.floor(clock()/1000)});
      activeAlarm=createPushAlarm({storage,store:makeStore(),transport:sender,clock});
    }
    return activeAlarm;
  }
  return {
    async fetch(request){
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
          return {result,status:200};
        }catch{return {result:{status:'unavailable'},status:503};}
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
