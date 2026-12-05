import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
const [engine,...paths]=process.argv.slice(2);
const rolloverSample=process.env.ARGUS_TEST_ROLL_AFTER==='1';
const {PGlite}=await import(engine);
const db=new PGlite(), run=t=>db.exec(t), rows=async(t,a=[])=>(await db.query(t,a)).rows;
const s='argus_typesafe_private', p=s+'.typesafe_permit_scope', k=s+'.typesafe_permit_keys', q=s+'.argus_typesafe_queue', c=s+'.argus_typesafe_checkpoint';
const prep=s+'.typesafe_prepare_native_recurring_v1', stage=s+'.typesafe_stage_recurring_on_hold_v1', activate=s+'.typesafe_activate_recurring_on_hold_v1';
const adm='argus_ts_recurring_admit', con='argus_ts_recurring_consume';
const sha=t=>createHash('sha256').update(t).digest('hex'), OWNER='3'.repeat(64), USAGE='2'.repeat(64),
 EPOCH='4'.repeat(64), POLICY='5'.repeat(64), MODEL='6'.repeat(64);
const check=(role,t,p)=>rows('SELECT pg_catalog.has_table_privilege($1,$2,$3) v',[role,t,p]);
const as=role=>run('RESET SESSION AUTHORIZATION;SET SESSION AUTHORIZATION '+role);
for(const path of paths) await run(await readFile(path,'utf8'));
assert.deepEqual(await rows("SELECT rolcanlogin l FROM pg_roles WHERE rolname IN ($1,$2)",[adm,con]),[{l:false},{l:false}]);
assert.deepEqual(await rows(`SELECT count(*) n FROM ${c}`),[{n:0}]);
assert.deepEqual(await rows(`SELECT count(*) n FROM ${p}`),[{n:0}]);
const [{e,date:nativeDate,end}]=await rows(`SELECT floor(extract(epoch FROM clock_timestamp()))::integer e,
  ((clock_timestamp() AT TIME ZONE 'UTC')::date)::text date,
  least(clock_timestamp()+interval '10 minutes',((((clock_timestamp() AT TIME ZONE 'UTC')::date)+1)::timestamp AT TIME ZONE 'UTC')) end`);
const tape=Array.from({length:2145},(_,i)=>sha('held-'+i)).sort();
await rows(`INSERT INTO ${k}(request_sha) SELECT unnest($1::text[])`,[tape]);
const bitmap=async()=> (await rows(`SELECT count(*) n, md5(string_agg(request_sha,',' ORDER BY request_sha)) s FROM ${k} WHERE nonce IS NULL`))[0];
const original=await bitmap();
const h={id:'fixture-activation-head-0001',sha:'a'.repeat(64),first:90,last:99};
const m={format:'argus-typesafe-budget-import-v1',legacy_usage_known:true,provider_usage_known:true,ownership_verified:true,day_utc:nativeDate,
 provider_start:new Date((e-20)*1000).toISOString(),provider_end:new Date(end).toISOString(),legacy_sha:'1'.repeat(64),usage_attestation_sha:USAGE,
 ownership_attestation_sha:OWNER,epoch_sha:EPOCH,policy_sha:POLICY,model_sha:MODEL,pause_until:new Date((e-10)*1000).toISOString(),
 next_at:new Date((e-10)*1000).toISOString(),blocked_request_sha:tape,
 meter:{daily_req_limit:4,daily_input_limit:30050,provider_req_limit:723,provider_input_limit:28000,
        provider_cost_limit:1001,provider_req_used:722,provider_input_used:20000,provider_cost_used:1000,input_per_call:8000,
        cost_per_call:1,min_gap_ms:1000,input_per_second:8000,daily_req_used:1,daily_input_used:50}};
const v={format:'argus-typesafe-recurring-on-hold-v1',manifest:m,head:h,activated_at:e-6,approved_at:e-4,
 spend:{as_of:e-5,usage_attestation_sha256:USAGE,rolling_30d_upper_microusd:rolloverSample?90000:4999999,utc_day_upper_microusd:rolloverSample?1000:159999,
 rolling_30d_limit_microusd:5000000,utc_day_limit_microusd:160000}};
const review=z=>{
  let body=JSON.stringify(z), hash=sha(body);
  const budget=JSON.stringify({format:'argus-typesafe-recurring-spend-v1',epoch_sha:z.manifest.epoch_sha,import_sha:hash,
   usage_sha:z.manifest.usage_attestation_sha,as_of:z.spend.as_of,exclusive_until:Math.floor(new Date(end).getTime()/1000),
   rolling_upper:z.spend.rolling_30d_upper_microusd,day_upper:z.spend.utc_day_upper_microusd,
   rolling_cap:z.spend.rolling_30d_limit_microusd,day_cap:z.spend.utc_day_limit_microusd});
  return [body,hash,budget,sha(budget)];
};
const invoke=(name,z=v)=>rows('SELECT '+name+'($1,$2,$3,$4) v',review(z));
await assert.rejects(invoke(prep,{...v,spend:{...v.spend,utc_day_upper_microusd:160000}}),/recurring_hold_spend_limit/);
assert.deepEqual(await rows(`SELECT count(*) n FROM ${c}`),[{n:0}]);
await assert.rejects(invoke(prep,{...v,manifest:{...m,meter:{...m.meter,provider_req_limit:724,daily_req_limit:4}}}),/first_epoch_exactly_one_debit/);
assert.deepEqual(await rows('SELECT count(*) n FROM '+c),[{n:0}]);
assert.deepEqual(await invoke(prep),[{v:true}]);
await assert.rejects(invoke(prep),/existing_scope_no_reset/);
assert.deepEqual(await rows(`SELECT count(*) n FROM ${p}`),[{n:0}]);
assert.deepEqual(await invoke(stage),[{v:true}]);
await run(`ALTER ROLE ${adm} LOGIN; ALTER ROLE ${con} LOGIN;
 CREATE ROLE native_test_bystander LOGIN;
 GRANT ${con} TO native_test_bystander`);
await as(con);
assert.deepEqual(await rows(`SELECT input_per_call FROM ${p} WHERE active AND singleton`),[]);
await assert.rejects(rows(`SELECT provider_cost_used FROM ${p}`),e=>e.code==='42501');
await assert.rejects(rows(`SELECT head FROM ${c}`),e=>e.code==='42501');
await assert.rejects(rows(`SELECT request_sha FROM ${k}`),e=>e.code==='42501');
await assert.rejects(invoke(activate),e=>e.code==='42501');
await as('postgres');assert.deepEqual(await invoke(activate),[{v:true}]);
await as(con);
assert.deepEqual(await rows('SELECT '+s+'.typesafe_recurring_budget_status_v1($1,$2,$3) v',[EPOCH,review(v)[1],review(v)[3]]),[{v:'ready'}]);
await as('native_test_bystander');await run('SET ROLE '+con);
assert.deepEqual(await rows(`SELECT input_per_call FROM ${p} WHERE active AND singleton`),[]);
await as(adm);
assert.equal((await rows(`SELECT head,activated_at FROM ${c} WHERE singleton FOR UPDATE`)).length,1);
assert.deepEqual(await check(adm,p,'SELECT'),[{v:false}]);
await assert.rejects(rows(`SELECT input_per_call FROM ${p}`),e=>e.code==='42501');
const h2={...h,id:'fixture-activation-head-0002',first:100,last:101};
const j0='b'.repeat(64), j1='c'.repeat(64), binding={format:'argus-typesafe-live-input-v1',post_id:'telegram:fixture101',source_id:'fixture'};
const create=(j,policy)=>rows(`INSERT INTO ${q}(job_key,binding,policy_sha,model_sha,published_at,row_sequence)
 VALUES($1,$2::jsonb,$3,$4,$5,101) ON CONFLICT(job_key) DO NOTHING`,[j,JSON.stringify(binding),policy,MODEL,e]);
await assert.rejects(create(j1,'7'.repeat(64)),e=>e.code==='42501');
await create(j0,POLICY); await create(j1,POLICY);
await rows(`UPDATE ${c} SET head=$1::jsonb WHERE singleton AND head=$2::jsonb`,[JSON.stringify(h2),JSON.stringify(h)]);
await assert.rejects(rows(`UPDATE ${q} SET state='ready'`),e=>e.code==='42501');
await as(con);
assert.equal((await rows(`SELECT epoch_sha,ownership_attestation_sha,usage_attestation_sha,policy_sha,model_sha,input_per_call
 FROM ${p} WHERE singleton AND active AND provider_start<=clock_timestamp() AND provider_end>clock_timestamp() AND import_sha=$1`,[sha(JSON.stringify(v))])).length,1);
const claim=async j=>(await rows(`WITH candidate AS (SELECT job_key FROM ${q} WHERE state='ready' AND job_key=$1 LIMIT 1 FOR UPDATE SKIP LOCKED)
 UPDATE ${q} t SET state='leased',fence=t.fence+1,lease_until=clock_timestamp()+interval '90 seconds'
 FROM candidate c WHERE t.job_key=c.job_key RETURNING t.job_key,t.binding,t.policy_sha,t.model_sha,t.fence`,[j]))[0];
const ticket=t=>JSON.stringify({job_key:t.job_key,binding:t.binding,policy_sha256:t.policy_sha,model_sha256:t.model_sha,fence:t.fence});
const reserve=(t,r)=>rows(`SELECT * FROM ${s}.typesafe_reserve_permit($1,$2,$3,6,$4)`,[EPOCH,ticket(t),r,randomUUID()]);
let first=await claim(j0);
assert.deepEqual(await reserve(first,tape[0]),[]);
assert.equal((await reserve(first,sha('first'))).length,1);
assert.deepEqual(await rows('SELECT '+s+'.typesafe_recurring_budget_status_v1($1,$2,$3) v',[EPOCH,review(v)[1],review(v)[3]]),[{v:'wait'}]);
assert.deepEqual(await reserve(await claim(j1),sha('second')),[]);
await assert.rejects(rows(`UPDATE ${q} SET request_sha=$1`,[sha('forgery')]),e=>e.code==='42501');
await as('postgres');
if (rolloverSample) {
 const historyBefore=(await rows('SELECT request_sha,nonce,cost_reserved FROM '+k+' WHERE nonce IS NOT NULL'))[0];
 const used1=(await rows('SELECT provider_req_used,provider_input_used,provider_cost_used FROM '+p))[0];
 await new Promise(r=>setTimeout(r,9350)); // Old 8-second native permit + 1s pacing.
 const [{now:today}]=await rows('SELECT floor(extract(epoch FROM clock_timestamp()))::integer now');
 const allocation=JSON.stringify({format:'argus-typesafe-epoch-rollover-v1',prev_epoch:EPOCH,import_sha:review(v)[1],
  prev_budget_review:review(v)[3],account_evidence:sha('current independent account review'),
  quota_evidence:sha('current independent pricing and quota review'),as_of:today,ends_at:today+180,
  rolling_upper:95000,day_upper:1100,requests:1,input_allowance:8000});
 const nextReview=sha(allocation);
 const call='SELECT '+s+'.typesafe_rollover_recurring_epoch_v1($1,$2) v';
 const args=[allocation,nextReview];
 if(PGlite.multiSession){
   const peer=new PGlite();
   try{
     await peer.exec('SELECT pg_advisory_lock(1095911253,1415139397)');
     await assert.rejects(rows(call,args),/rollover_consumer_busy/);
     await peer.exec('SELECT pg_advisory_unlock(1095911253,1415139397)');
     await run('BEGIN');
     try{
       await rows(call,args);
       await assert.rejects(peer.query(call,args),/rollover_consumer_busy/);
     } finally {await run('ROLLBACK');}
     assert.equal((await rows('SELECT epoch_sha e FROM '+p))[0].e,EPOCH);
     assert.deepEqual((await rows('SELECT provider_req_used,provider_input_used,provider_cost_used FROM '+p))[0],used1);
     console.log('Independent native consumer/owner sessions serialize; explicit rollback proved no epoch or counters committed');
   } finally{await peer.close();}
 }
 const [{v:nextEpoch}]=await rows(call,args);
 assert.notEqual(nextEpoch,EPOCH);
 assert.deepEqual((await rows('SELECT provider_req_used,provider_input_used,provider_cost_used FROM '+p))[0],used1);
 assert.deepEqual((await rows('SELECT request_sha,nonce,cost_reserved FROM '+k+' WHERE nonce IS NOT NULL'))[0],historyBefore);
 assert.deepEqual(await bitmap(),original);
 await as(adm);
 const newJob='d'.repeat(64); await create(newJob,POLICY);
 await as(con);
 assert.deepEqual(await rows('SELECT '+s+'.typesafe_recurring_budget_status_v1($1,$2,$3) v',[EPOCH,review(v)[1],review(v)[3]]),[{v:'blocked'}]);
 assert.deepEqual(await rows('SELECT '+s+'.typesafe_recurring_budget_status_v1($1,$2,$3) v',[nextEpoch,review(v)[1],nextReview]),[{v:'ready'}]);
 const t=await claim(newJob);
 const nonce=randomUUID(), digest=sha('one post-rotation debit');
 assert.deepEqual(await rows('SELECT * FROM '+s+'.typesafe_reserve_permit($1,$2,$3,6,$4)',[EPOCH,ticket(t),digest,nonce]),[]);
 assert.equal((await rows('SELECT * FROM '+s+'.typesafe_reserve_permit($1,$2,$3,6,$4)',[nextEpoch,ticket(t),digest,nonce])).length,1);
 await as('postgres');
 assert.equal((await rows('SELECT count(*) n FROM '+k+' WHERE nonce IS NOT NULL'))[0].n,2);
 console.log('Recurring successor uses same scoped roles, fences old epoch, leaves pre-rollover debit and hold set byte-identical and consumes only explicitly reviewed new slot');
}
await as('postgres');
assert.deepEqual(await bitmap(),original);
assert.equal(original.n,2145);
await db.close();
console.log('Recurring first-epoch roles validated: one reservation at both limits, second blocked, NOLOGIN install, seed rollback on budget/one-call mismatch, 2145 preserved without provider traffic');
