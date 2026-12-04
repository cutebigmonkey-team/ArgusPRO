const MAX_DEVICES=8, REQUESTS_PER_MINUTE=20, EVENT_MAX_AGE=600, TTL=86400;
const POST_ID=/^(?:[a-f0-9]{64}|[a-z][a-z0-9_-]{0,23}:[A-Za-z0-9_-][A-Za-z0-9_./:-]{0,159})$/;
export const validPushPostId=id=>typeof id==='string'&&POST_ID.test(id);
const hex=bytes=>Array.from(new Uint8Array(bytes),x=>x.toString(16).padStart(2,'0')).join('');
export async function endpointId(endpoint) {
  return hex(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(endpoint)));
}

export class D1PushStore {
  constructor(db){this.db=db;}
  async cursor() {
    const row=await this.db.prepare('SELECT descriptor FROM push_archive_cursor WHERE singleton=1').bind().first();
    return row?.descriptor??null;
  }
  async baseline(descriptor) {
    await this.db.prepare('INSERT OR IGNORE INTO push_archive_cursor(singleton,descriptor) VALUES(1,?)').bind(descriptor).run();
  }
  async stagePage({before,after,events},now) {
    // D1 batch is transactional. Each insert is conditional on the same
    // old descriptor, so a concurrent relay cannot stage stale cursor work.
    const rows=[...new Map(events.map(e=>[e.id,e])).values()].filter(e=>
      validPushPostId(e.id)&&Number.isSafeInteger(e.verifiedAt)&&e.verifiedAt>=now-EVENT_MAX_AGE&&e.verifiedAt<=now);
    if(rows.length>320)throw new Error('push_page_event_budget');
    const inserts=[];
    // One variable-bound multi-row statement per 40 events, well below
    // D1's 100 bindings per prepared statement.
    for(let i=0;i<rows.length;i+=40){
      const part=rows.slice(i,i+40);
      inserts.push(this.db.prepare(`WITH verified(id,verified_at) AS (VALUES ${part.map(()=>'(?,?)').join(',')})
        INSERT OR IGNORE INTO push_outbox(endpoint_id,event_id,enqueued_at,expires_at)
        SELECT d.endpoint_id,v.id,?,? FROM verified v CROSS JOIN push_devices d
        JOIN auth_users u ON u.username=d.owner
        WHERE d.registered_at<v.verified_at AND d.expires_at>? AND u.enabled=1 AND u.must_change=0
        AND u.version=d.owner_version
        AND EXISTS(SELECT 1 FROM push_archive_cursor WHERE singleton=1 AND descriptor=?)`)
        .bind(...part.flatMap(e=>[e.id,e.verifiedAt]),now,now+TTL,now,before));
    }
    const result=await this.db.batch([...inserts,this.db.prepare(
      'UPDATE push_archive_cursor SET descriptor=? WHERE singleton=1 AND descriptor=?').bind(after,before)]);
    return result.at(-1)?.meta?.changes===1;
  }
  async rateLimit(owner,now) {
    const minute=Math.floor(now/60);
    const row=await this.db.prepare(`INSERT INTO push_rate(owner,minute,hits) VALUES(?,?,1)
      ON CONFLICT(owner) DO UPDATE SET hits=CASE WHEN minute=excluded.minute THEN hits+1 ELSE 1 END,
        minute=excluded.minute WHERE minute<>excluded.minute OR hits<?
      RETURNING hits`).bind(owner,minute,REQUESTS_PER_MINUTE).first();
    return !row;
  }
  async subscribe(session,device,now) {
    const {username,version}=session;
    const {id,endpoint,p256dh,auth,language,expires}=device;
    return !!await this.db.prepare(`INSERT INTO push_devices
      (endpoint_id,owner,owner_version,endpoint,p256dh,auth,language,registered_at,expires_at)
      SELECT ?,?,?,?,?,?,?,?,? WHERE
      EXISTS(SELECT 1 FROM auth_users WHERE username=? AND version=? AND enabled=1 AND must_change=0)
      AND (SELECT COUNT(*) FROM push_devices WHERE owner=? AND owner_version=? AND endpoint_id<>? AND expires_at>?)<?
      ON CONFLICT(endpoint_id) DO UPDATE SET owner_version=excluded.owner_version,
        endpoint=excluded.endpoint,p256dh=excluded.p256dh,auth=excluded.auth,language=excluded.language,
        registered_at=CASE WHEN push_devices.owner_version=excluded.owner_version AND push_devices.expires_at>?
          THEN push_devices.registered_at ELSE excluded.registered_at END,
        expires_at=excluded.expires_at WHERE push_devices.owner=excluded.owner
      RETURNING endpoint_id`)
      .bind(id,username,version,endpoint,p256dh,auth,language,now,expires,
        username,version,username,version,id,now,MAX_DEVICES,now).first();
  }
  async status(session,id,now) {
    return !!await this.db.prepare(`SELECT 1 AS active FROM push_devices d JOIN auth_users u ON u.username=d.owner
      WHERE d.endpoint_id=? AND d.owner=? AND d.owner_version=? AND d.expires_at>?
      AND u.enabled=1 AND u.must_change=0 AND u.version=d.owner_version`)
      .bind(id,session.username,session.version,now).first();
  }
  async unsubscribe(session,id,now) {
    // Keep an expired opaque ownership marker through the receipt TTL so
    // duplicate subscription retries cannot reclaim another user's endpoint.
    await this.db.prepare('UPDATE push_devices SET expires_at=MIN(expires_at,?) WHERE endpoint_id=? AND owner=? AND owner_version=?')
      .bind(now,id,session.username,session.version).run();
  }
  async enqueueVerifiedPost(event,now) {
    const {id,verifiedAt,archiveVerified,isNew,backfill,sample}=event||{};
    if(!validPushPostId(id)||archiveVerified!==true||isNew!==true||
      backfill!==false||sample!==false||!Number.isSafeInteger(verifiedAt)||
      verifiedAt<now-EVENT_MAX_AGE||verifiedAt>now)return 0;
    const result=await this.db.prepare(`INSERT OR IGNORE INTO push_outbox(endpoint_id,event_id,enqueued_at,expires_at)
      SELECT d.endpoint_id,?,?,? FROM push_devices d JOIN auth_users u ON u.username=d.owner
      WHERE d.registered_at<? AND d.expires_at>? AND u.enabled=1 AND u.must_change=0 AND u.version=d.owner_version`)
      .bind(id,now,now+TTL,verifiedAt,now).run();
    return result?.meta?.changes||0;
  }
  async nextDue(now) {
    const row=await this.db.prepare(`SELECT MIN(MAX(o.not_before,o.claim_expires)) AS due
      FROM push_outbox o JOIN push_devices d USING(endpoint_id)
      JOIN auth_users u ON u.username=d.owner
      WHERE o.settled IS NULL AND o.attempt<4 AND o.enqueued_at>? AND o.expires_at>?
      AND d.registered_at<o.enqueued_at AND d.expires_at>?
      AND u.enabled=1 AND u.must_change=0 AND u.version=d.owner_version
      AND MAX(o.not_before,o.claim_expires)<MIN(o.enqueued_at+300,o.expires_at,d.expires_at)`)
      .bind(now-300,now,now).first();
    return row?.due??null;
  }
  async claimNext(claim,now) {
    const row=await this.db.prepare(`UPDATE push_outbox SET claim=?,claim_expires=?,attempt=attempt+1
      WHERE (endpoint_id,event_id)=(
        SELECT o.endpoint_id,o.event_id FROM push_outbox o JOIN push_devices d USING(endpoint_id)
        JOIN auth_users u ON u.username=d.owner
        WHERE o.settled IS NULL AND o.attempt<4 AND o.not_before<=? AND o.claim_expires<=?
        AND o.enqueued_at>? AND o.expires_at>? AND d.registered_at<o.enqueued_at AND d.expires_at>?
        AND u.enabled=1 AND u.must_change=0 AND u.version=d.owner_version ORDER BY o.enqueued_at,o.event_id LIMIT 1
      ) RETURNING endpoint_id,event_id,attempt,enqueued_at`)
      .bind(claim,now+60,now,now,now-300,now,now).first();
    if(!row)return null;
    // A revocation can race a delivery lease; recheck before giving the
    // trusted adapter any subscription material.
    const device=await this.db.prepare(`SELECT d.endpoint,d.p256dh,d.auth,d.language,d.registered_at,d.owner_version
      FROM push_devices d JOIN auth_users u ON u.username=d.owner JOIN push_outbox o USING(endpoint_id)
      WHERE d.endpoint_id=? AND o.event_id=? AND o.claim=? AND d.registered_at<o.enqueued_at
      AND d.expires_at>? AND u.enabled=1 AND u.must_change=0 AND u.version=d.owner_version`)
      .bind(row.endpoint_id,row.event_id,claim,now).first();
    return device?{...row,device,claim}:null;
  }
  async settle(work,outcome,now) {
    const {endpoint_id,event_id,claim,attempt,device}=work;
    const update=this.db.prepare(`UPDATE push_outbox SET claim=NULL,claim_expires=0,not_before=?,settled=?
      WHERE endpoint_id=? AND event_id=? AND claim=?`)
      .bind(now+15*2**(attempt-1),outcome==='retry'?null:outcome,endpoint_id,event_id,claim);
    if(outcome!=='gone'){await update.run();return;}
    const revoke=this.db.prepare(`UPDATE push_devices SET expires_at=MIN(expires_at,?)
      WHERE endpoint_id=? AND registered_at=? AND owner_version=? AND p256dh=? AND auth=?
      AND EXISTS(SELECT 1 FROM push_outbox WHERE endpoint_id=? AND event_id=? AND claim=?)`)
      .bind(now,endpoint_id,device.registered_at,device.owner_version,device.p256dh,device.auth,endpoint_id,event_id,claim);
    await this.db.batch([revoke,update]);
  }
  async prune(now) {
    // A dedup receipt cannot remain usable after its originating event is
    // stale. Delete revoked device key material once the receipt window ends.
    await this.db.batch([
      this.db.prepare('DELETE FROM push_outbox WHERE expires_at<=?').bind(now),
      this.db.prepare('DELETE FROM push_devices WHERE expires_at<=?').bind(now-TTL),
      this.db.prepare('DELETE FROM push_rate WHERE minute<?').bind(Math.floor(now/60)-2),
    ]);
  }
}
