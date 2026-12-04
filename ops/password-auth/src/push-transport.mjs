import {canonicalPushEndpoint} from './push-api.mjs';

const encode = new TextEncoder();
const keyAlgorithm = {name:'ECDH',namedCurve:'P-256'};
const jwtAlgorithm = {name:'ECDSA',namedCurve:'P-256'};
const jwtSigning = {name:'ECDSA',hash:'SHA-256'};
const b64 = bytes => btoa(String.fromCharCode(...bytes)).replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
const join = (...parts) => {
  const buf=new Uint8Array(parts.reduce((n,p)=>n+p.length,0));
  let offset=0;
  for(const part of parts){buf.set(part,offset);offset+=part.length;}
  return buf;
};
function decode(value,length) {
  if(typeof value!=='string'||value.length!==Math.ceil(length*4/3)||!/^[A-Za-z0-9_-]+$/.test(value))throw new Error('invalid_push_key');
  const bytes=Uint8Array.from(atob(value.replaceAll('-','+').replaceAll('_','/')),c=>c.charCodeAt(0));
  if(bytes.length!==length||b64(bytes)!==value)throw new Error('invalid_push_key');
  return bytes;
}
async function hkdf(ikm,salt,info,length) {
  const key=await crypto.subtle.importKey('raw',ikm,'HKDF',false,['deriveBits']);
  return new Uint8Array(await crypto.subtle.deriveBits({name:'HKDF',hash:'SHA-256',salt,info},key,length*8));
}

// RFC 8291 single-record aes128gcm encoding. An ephemeral P-256 key and
// random salt are generated independently for every attempt.
async function encrypt(payload,keys) {
  const plaintext=encode.encode(payload);
  if(plaintext.length>3072)throw new Error('push_payload_too_large');
  const clientBytes=decode(keys?.p256dh,65);
  const auth=decode(keys?.auth,16);
  const client=await crypto.subtle.importKey('raw',clientBytes,keyAlgorithm,false,[]);
  const server=await crypto.subtle.generateKey(keyAlgorithm,false,['deriveBits']);
  const serverBytes=new Uint8Array(await crypto.subtle.exportKey('raw',server.publicKey));
  const shared=new Uint8Array(await crypto.subtle.deriveBits({...keyAlgorithm,public:client},server.privateKey,256));
  const salt=crypto.getRandomValues(new Uint8Array(16));
  const ikm=await hkdf(shared,auth,join(encode.encode('WebPush: info\0'),clientBytes,serverBytes),32);
  const cek=await hkdf(ikm,salt,encode.encode('Content-Encoding: aes128gcm\0'),16);
  const iv=await hkdf(ikm,salt,encode.encode('Content-Encoding: nonce\0'),12);
  const key=await crypto.subtle.importKey('raw',cek,{name:'AES-GCM'},false,['encrypt']);
  const ciphertext=new Uint8Array(await crypto.subtle.encrypt({name:'AES-GCM',iv},key,join(plaintext,Uint8Array.of(2))));
  const record=Uint8Array.of(0,0,16,0,serverBytes.length);
  return join(salt,record,serverBytes,ciphertext);
}

export async function createWebPushTransport({publicKey,privateKey,subject,fetcher=fetch,
  clock=()=>Math.floor(Date.now()/1000)}={}) {
  const xy=decode(publicKey,65);
  if(xy[0]!==4||typeof subject!=='string'||subject.length>256||
      !(/^(mailto:[^\s@]+@[^\s@]+|https:\/\/[^\s]+)$/.test(subject)))throw new Error('invalid_vapid_config');
  if(subject.startsWith('https://')){
    const contact=new URL(subject);
    if(!contact.hostname||contact.username||contact.password||contact.hash)throw new Error('invalid_vapid_config');
  }
  decode(privateKey,32);
  const params={kty:'EC',crv:'P-256',x:b64(xy.slice(1,33)),y:b64(xy.slice(33))};
  const key=await crypto.subtle.importKey('jwk',{...params,d:privateKey},jwtAlgorithm,false,['sign']);
  const verifyKey=await crypto.subtle.importKey('jwk',params,jwtAlgorithm,false,['verify']);
  const check=encode.encode('argus-web-push-key-pair');
  if(!await crypto.subtle.verify(jwtSigning,verifyKey,await crypto.subtle.sign(jwtSigning,key,check),check))
    throw new Error('invalid_vapid_key_pair');
  return {
    // Transport readiness only. Enrollment additionally requires a live
    // archive bridge and a scheduler health receipt in its injected sender.
    publicKey, ready:()=>true,
    async deliver({subscription,payload,ttl,topic,urgency}) {
      const endpoint=canonicalPushEndpoint(subscription?.endpoint);
      if(!endpoint||!Number.isInteger(ttl)||ttl<1||ttl>300||typeof payload!=='string'||
          !/^[A-Za-z0-9_-]{1,32}$/.test(topic??'')||urgency!=='normal')
        throw new Error('invalid_push_delivery');
      const audience=new URL(endpoint).origin;
      const header=b64(encode.encode(JSON.stringify({typ:'JWT',alg:'ES256'})));
      const claims=b64(encode.encode(JSON.stringify({aud:audience,exp:clock()+3600,sub:subject})));
      const token=header+'.'+claims;
      const signature=b64(new Uint8Array(await crypto.subtle.sign(jwtSigning,key,encode.encode(token))));
      const body=await encrypt(payload,subscription.keys);
      const response=await fetcher(endpoint,{
        method:'POST',redirect:'error',signal:AbortSignal.timeout(10000),
        headers:{Authorization:'vapid t='+token+'.'+signature+', k='+publicKey,
          'Content-Type':'application/octet-stream','Content-Encoding':'aes128gcm',
          TTL:String(ttl),Topic:topic,Urgency:urgency},
        body,
      });
      if(response.body) void response.body.cancel().catch(()=>{});
      return response.status;
    },
  };
}
