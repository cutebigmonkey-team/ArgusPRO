import {createPushDispatcher} from './push-dispatch.mjs';

const MAX_SENDS=8, REARM_MS=1000, WATCHDOG_MS=120000, MAX_BACKOFF_MS=300000;
const FAILURE='push_alarm_failures', PAUSE='push_alarm_pause_until';
const quotaError=error=>error?.code==='D1_DAILY_QUOTA_EXCEEDED'||
  /D1[^\n]{0,140}(?:daily[^\n]{0,50}(?:limit|quota)|(?:limit|quota)[^\n]{0,50}daily)/i.test(String(error?.message||''));
const tomorrow=now=>(Math.floor(now/86400000)+1)*86400000+15000;

// Bind to a single private Durable Object for all devices. The producer
// uses stage() on this same object for the final D1 transaction. wake()
// only requests a sweep. Jobs and dedup receipts live in D1.
export function createPushAlarm({storage,store,transport,clock=Date.now}) {
  const seconds=()=>Math.floor(clock()/1000);
  const drain=createPushDispatcher({store,transport,clock:seconds});
  let tail=Promise.resolve();
  function serial(work){
    const result=tail.then(work,work);
    tail=result.catch(()=>{});
    return result;
  }
  async function earlier(timestamp){
    const prior=await storage.getAlarm();
    if(prior===null||prior>timestamp)await storage.setAlarm(timestamp);
  }
  return {
    stage:work=>serial(async()=>{
      const pause=(await storage.get(PAUSE))||0;
      await earlier(Math.max(clock()+REARM_MS,pause));
      // The alarm cannot run before this transaction settles because
      // both operations are serialized inside the same private object.
      return work();
    }),
    wake:()=>serial(async()=>{
      const pause=(await storage.get(PAUSE))||0;
      await earlier(Math.max(clock()+REARM_MS,pause));
    }),
    alarm:()=>serial(async()=>{
      // At-least-once platform alarms have limited automatic retries. Set a
      // watchdog before touching D1 so interruption cannot strand the outbox.
      const start=clock();
      const pause=(await storage.get(PAUSE))||0;
      if(pause>start){
        await storage.setAlarm(pause);
        return {status:'paused'};
      }
      await storage.setAlarm(start+WATCHDOG_MS);
      try {
        const stats=await drain({limit:MAX_SENDS});
        const due=await store.nextDue(seconds());
        if(!stats.ready&&due!==null)throw new Error('push_transport_unavailable');
        await storage.delete([FAILURE,PAUSE]);
        if(due===null)await storage.deleteAlarm();
        else await storage.setAlarm(Math.max(clock()+REARM_MS,due*1000));
        return {status:'checked',...stats};
      } catch(error){
        const previous=(await storage.get(FAILURE))||0;
        const failures=Math.min(8,previous+1);
        const canRetry=quotaError(error)?tomorrow(clock()):
          clock()+Math.min(MAX_BACKOFF_MS,15000*2**(failures-1));
        await storage.put({[FAILURE]:failures,[PAUSE]:canRetry});
        await storage.setAlarm(canRetry);
        return {status:quotaError(error)?'daily_quota':'retry'};
      }
    }),
  };
}
