// One bounded, password-session-scoped preview. No credentials, history pages,
// analytics or media bytes are persisted here. The caller verifies the producer
// envelope before storage and again after loading it from IndexedDB.
const DB = 'argus-feed-preview-v1';
const STORE = 'feed';
const SLOT = 'current';
const MAX = 2 * 1024 * 1024;
const MAX_AGE = 24 * 60 * 60 * 1000;

function open(factory) {
  return new Promise(resolve => {
    if(!factory) return resolve(null);
    let request;
    try { request=factory.open(DB,1); } catch { return resolve(null); }
    request.onupgradeneeded=()=>request.result.createObjectStore(STORE);
    request.onerror=request.onblocked=()=>resolve(null);
    request.onsuccess=()=>resolve(request.result);
  });
}

export function createFeedCache({
  factory=()=>globalThis.indexedDB,
  now=Date.now,
  fingerprint=async id=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',
    new TextEncoder().encode('argus:password-feed:v1:'+id))),n=>n.toString(16).padStart(2,'0')).join(''),
}={}) {
  let owner='', epoch=0;
  let barrier=Promise.resolve();
  async function transaction(mode, operation) {
    let db;
    try {
      db=await open(factory());
      if(!db)return null;
      return await new Promise(resolve=>{
        const tx=db.transaction(STORE,mode);
        const store=tx.objectStore(STORE);
        let result=null;
        tx.oncomplete=()=>resolve(result);
        tx.onabort=tx.onerror=()=>resolve(null);
        const request=store.get(SLOT);
        request.onsuccess=()=>{
          try {result=operation(request.result,store);} catch {tx.abort();}
        };
      });
    } catch {return null;} finally {db?.close();}
  }
  function bind(accountId) {
    const mine=++epoch;
    owner='';
    barrier=barrier.then(async()=>{
      const id=typeof accountId==='string'&&accountId.length<=512&&accountId.trim()===accountId?accountId:'';
      const scope=id?await fingerprint(id):'';
      if(mine!==epoch)return;
      await transaction('readwrite',(row,store)=>{
        if(mine!==epoch)return;
        if(!scope)store.delete(SLOT);
        else if(row?.owner!==scope)store.put({owner:scope},SLOT);
      });
      if(mine===epoch)owner=scope;
    }).catch(()=>{});
    return barrier;
  }
  async function read() {
    const mine=epoch;
    await barrier;
    const scope=owner;
    if(!scope||mine!==epoch)return null;
    const envelope=await transaction('readonly',row=>{
      if(row?.owner!==scope||!Number.isFinite(row.savedAt)||row.savedAt>now()||
         now()-row.savedAt>MAX_AGE||typeof row.envelope?.payload!=='string'||
         row.envelope.payload.length>MAX)return null;
      return row.envelope;
    });
    return mine===epoch?envelope:null;
  }
  async function remember(envelope) {
    const mine=epoch;
    if(!envelope||typeof envelope.payload!=='string'||
       envelope.payload.length>MAX||new TextEncoder().encode(envelope.payload).byteLength>MAX)return false;
    await barrier;
    const scope=owner;
    if(!scope||mine!==epoch)return false;
    const result=await transaction('readwrite',(row,store)=>{
      if(mine!==epoch||row?.owner!==scope)return false;
      const previous=row.envelope, sequence=envelope.head?.last??0, prior=previous?.head?.last??0;
      if(previous&&(sequence<prior||(sequence===prior&&
         (envelope.head?.sha!==previous.head?.sha||Date.parse(envelope.generated_at)<Date.parse(previous.generated_at)))||
         envelope.sha256===previous.sha256))return false;
      // Only the producer protocol fields are saved.
      const {schema,generated_at,head,payload,sha256}=envelope;
      const pointer=head===null?null:{id:head.id,first:head.first,last:head.last,sha:head.sha};
      store.put({owner:scope,savedAt:now(),envelope:{schema,generated_at,head:pointer,payload,sha256}},SLOT);
      return true;
    });
    return mine===epoch&&result===true;
  }
  return {bind,read,remember,clear:()=>bind(null),unbind(){++epoch;owner='';}};
}
