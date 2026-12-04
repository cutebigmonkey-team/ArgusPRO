import {endpointId} from './push-store.mjs';

const configure=Object.freeze({ready:false});
const MAX_BODY=4096, LEASE=30*86400;
const invalid=(status=400)=>Object.assign(new Error('push_invalid'),{status});

export function canonicalPushEndpoint(value) {
  if(typeof value!=='string'||value.length>1024||/[\\\s\u0000-\u001f\u007f]/.test(value))return null;
  let url;
  try {url=new URL(value);} catch{return null;}
  if(url.protocol!=='https:'||url.username||url.password||url.port||url.search||url.hash||url.href!==value)return null;
  const {hostname,pathname}=url;
  const safe=hostname==='fcm.googleapis.com'&&/^\/(?:fcm\/send|wp)\/[A-Za-z0-9_:=-]+$/.test(pathname) ||
    hostname==='updates.push.services.mozilla.com'&&/^\/wpush\/v[12]\/[A-Za-z0-9_=-]+$/.test(pathname) ||
    /^[a-z0-9-]+\.push\.apple\.com$/.test(hostname)&&/^\/[A-Za-z0-9_./=-]+$/.test(pathname)&&pathname.length>1;
  return safe?url.href:null;
}
function decodeKey(value,length) {
  if(typeof value!=='string'||!(/^[A-Za-z0-9_-]+$/).test(value)||value.length!==Math.ceil(length*4/3))return null;
  try {
    const padded=value.replace(/-/g,'+').replace(/_/g,'/').padEnd(Math.ceil(value.length/4)*4,'=');
    const buf=Uint8Array.from(atob(padded),c=>c.charCodeAt(0));
    return buf.length===length&&btoa(String.fromCharCode(...buf)).replace(/=/g,'').replace(/\+/g,'-').replace(/\//g,'_')===value?buf:null;
  }catch{return null;}
}
async function publicKey(value) {
  const bytes=decodeKey(value,65);
  if(bytes?.[0]!==4)return false;
  try {await crypto.subtle.importKey('raw',bytes,{name:'ECDH',namedCurve:'P-256'},false,[]);return true;}
  catch{return false;}
}
async function readBoundedJson(request) {
  if(!/^application\/json(?:\s*;|$)/i.test(request.headers.get('Content-Type')||''))throw invalid(415);
  if(Number(request.headers.get('Content-Length'))>MAX_BODY)throw invalid(413);
  const reader=request.body?.getReader(), decoder=new TextDecoder('utf-8',{fatal:true});
  if(!reader)throw invalid();
  let size=0, text='';
  try {
    for(;;){
      const {done,value}=await reader.read();
      if(done)break;
      if((size+=value.byteLength)>MAX_BODY){await reader.cancel();throw invalid(413);}
      text+=decoder.decode(value,{stream:true});
    }
    const body=JSON.parse(text+decoder.decode());
    if(!body||Array.isArray(body)||typeof body!=='object')throw invalid();
    return body;
  }catch(error){throw error?.status?error:invalid();}
  finally {reader.releaseLock();}
}

export function createPushApi({store,sender=null,clock=()=>Math.floor(Date.now()/1000)}) {
  return async function push({request,path,session}) {
    const action={
      'GET /api/push/config':'config',
      'POST /api/push/status':'status',
      'POST /api/push/subscribe':'subscribe',
      'POST /api/push/unsubscribe':'unsubscribe',
    }[request.method+' '+path];
    if(!action)return {data:{error:'not_found'},status:404};
    if(!sender&&action!=='unsubscribe') return action==='config'?{data:configure,status:200}:{data:{error:'push_unavailable'},status:503};
    const now=clock();
    if(await store.rateLimit(session.username,now))throw invalid(429);
    // A public key or an env flag alone is not a readiness receipt. The
    // deployed sender must provide evidence of current end-to-end readiness.
    let ready=false;
    try {
      ready=typeof sender?.ready==='function'&&await sender.ready(session)===true&&await publicKey(sender.publicKey);
    }catch {/* Fail closed if the dispatcher health check is unavailable. */}
    if(action==='config')return {data:ready?{ready:true,public_key:sender.publicKey}:configure,status:200};
    if(!ready&&action!=='unsubscribe')return {data:{error:'push_unavailable'},status:503};
    const body=await readBoundedJson(request);
    const sub=body.subscription;
    const endpoint=canonicalPushEndpoint(action==='subscribe'?sub?.endpoint:body.endpoint);
    if(!endpoint)throw invalid();
    const id=await endpointId(endpoint);
    if(action==='status')return {data:{active:await store.status(session,id,now)},status:200};
    if(action==='unsubscribe'){
      await store.unsubscribe(session,id,now);
      return {data:{active:false},status:200};
    }
    const auth=sub?.keys?.auth,p256dh=sub?.keys?.p256dh;
    if(!decodeKey(auth,16)||!await publicKey(p256dh)||!['uk','en'].includes(body.language))throw invalid();
    let expires=now+LEASE;
    if(sub.expirationTime!=null){
      if(!Number.isSafeInteger(sub.expirationTime)||Math.floor(sub.expirationTime/1000)<=now)throw invalid();
      expires=Math.min(expires,Math.floor(sub.expirationTime/1000));
    }
    const active=await store.subscribe(session,{id,endpoint,p256dh,auth,language:body.language,expires},now);
    return active?{data:{active:true},status:200}:{data:{error:'push_unavailable'},status:409};
  };
}
