import {canonicalPushEndpoint} from './push-api.mjs';
import {endpointId} from './push-store.mjs';

// No default transport, secrets, sign-in or network calls. An approved
// standards-based Web Push adapter must be injected explicitly by a deployer.
// It must encrypt and sign, reject redirects/private egress, and time out
// within 15s. A 2xx is gateway acceptance only, never display evidence.
export function createPushDispatcher({store,transport,clock=()=>Math.floor(Date.now()/1000),
  claim=()=>crypto.randomUUID()}={}) {
  return async function drain({limit=8}={}) {
    const stats={ready:false,attempted:0,accepted:0,retry:0,gone:0,abandoned:0};
    if(typeof transport?.ready!=='function'||typeof transport?.deliver!=='function')return stats;
    try {if(await transport.ready()!==true)return stats;} catch {return stats;}
    stats.ready=true;
    const count=Math.max(1,Math.min(8,Number.isInteger(limit)?limit:8));
    for(let i=0;i<count;i++){
      const job=await store.claimNext(claim(),clock());
      if(!job)break;
      let outcome='abandoned';
      const endpoint=canonicalPushEndpoint(job.device.endpoint);
      const ttl=Math.min(300,job.enqueued_at+300-clock());
      if(endpoint&&ttl>0){
        ++stats.attempted;
        let code;
        try {
          const payload=JSON.stringify({version:1,type:'verified_post',id:job.event_id,
            language:job.device.language==='en'?'en':'uk'});
          code=await transport.deliver({
            subscription:{endpoint,keys:{p256dh:job.device.p256dh,auth:job.device.auth}},
            payload,ttl,topic:(await endpointId(job.event_id)).slice(0,32),urgency:'normal',
          });
        }catch{/* Classify errors without reading upstream bodies or exposing raw destinations. */}
        if(Number.isInteger(code)&&code>=200&&code<300)outcome='accepted';
        else if(code===404||code===410)outcome='gone';
        else if(job.attempt<4&&(code===undefined||code===408||code===429||code>=500&&code<600))outcome='retry';
      }
      await store.settle(job,outcome,clock());
      ++stats[outcome];
    }
    return stats;
  };
}
