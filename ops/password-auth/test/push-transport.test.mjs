import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createDecipheriv,createECDH,generateKeyPairSync,hkdfSync,randomBytes,verify} from 'node:crypto';
import {createWebPushTransport} from '../src/push-transport.mjs';

const b64=buf=>Buffer.from(buf).toString('base64url');
const from64=str=>Buffer.from(str,'base64url');
function fixture(fetcher) {
  const pair=generateKeyPairSync('ec',{namedCurve:'prime256v1'});
  const jwk=pair.privateKey.export({format:'jwk'});
  const publicKey=b64(Buffer.concat([Buffer.of(4),from64(jwk.x),from64(jwk.y)]));
  const ua=createECDH('prime256v1');
  ua.generateKeys();
  const auth=randomBytes(16);
  const endpoint='https://web.push.apple.com/example-subscription';
  const now=1796340000;
  const options={publicKey,privateKey:jwk.d,subject:'mailto:nobody@example.com',clock:()=>now,fetcher};
  const job={subscription:{endpoint,keys:{p256dh:b64(ua.getPublicKey()),auth:b64(auth)}},
    payload:JSON.stringify({id:'sample-event',language:'uk'}),ttl:128,topic:'unique-post',urgency:'normal'};
  return {options,job,pair,ua,auth,now};
}
function decrypt(body,ua,auth) {
  const wire=Buffer.from(body);
  assert.equal(wire.readUInt32BE(16),4096);
  assert.equal(wire[20],65);
  const server=wire.subarray(21,86);
  const salt=wire.subarray(0,16);
  const secret=ua.computeSecret(server);
  const ikm=hkdfSync('sha256',secret,auth,Buffer.concat([Buffer.from('WebPush: info\0'),ua.getPublicKey(),server]),32);
  const key=hkdfSync('sha256',ikm,salt,'Content-Encoding: aes128gcm\0',16);
  const iv=hkdfSync('sha256',ikm,salt,'Content-Encoding: nonce\0',12);
  const cipher=createDecipheriv('aes-128-gcm',Buffer.from(key),Buffer.from(iv));
  cipher.setAuthTag(wire.subarray(-16));
  const plain=Buffer.concat([cipher.update(wire.subarray(86,-16)),cipher.final()]);
  assert.equal(plain.at(-1),2);
  return plain.subarray(0,-1).toString();
}
test('gateway contract uses valid ES256 VAPID and the recipient decrypts both attempts',async()=>{
  const requests=[];
  const {options,job,pair,ua,auth,now}=fixture(async(url,init)=>{
    requests.push({url,...init});
    return new Response(null,{status:201});
  });
  const transport=await createWebPushTransport(options);
  assert.equal(transport.ready(),true);
  assert.equal(await transport.deliver(job),201);
  assert.equal(await transport.deliver(job),201);
  for(const r of requests){
    assert.equal(r.url,job.subscription.endpoint);
    assert.equal(r.method,'POST');
    assert.equal(r.redirect,'error');
    assert.ok(r.signal instanceof AbortSignal);
    assert.equal(r.headers['Content-Encoding'],'aes128gcm');
    assert.equal(r.headers.TTL,'128');
    assert.equal(r.headers.Topic,job.topic);
    const parts=/^vapid t=([^,]+), k=(.+)$/.exec(r.headers.Authorization);
    assert.equal(parts[2],options.publicKey);
    const [head,claims,sig]=parts[1].split('.');
    assert.equal(JSON.parse(from64(head)).alg,'ES256');
    assert.deepEqual(JSON.parse(from64(claims)),{aud:'https://web.push.apple.com',exp:now+3600,sub:options.subject});
    assert.ok(verify('sha256',Buffer.from(head+'.'+claims),{key:pair.publicKey,dsaEncoding:'ieee-p1363'},from64(sig)));
    assert.equal(decrypt(r.body,ua,auth),job.payload);
  }
  assert.notDeepEqual(requests[0].body.slice(0,16),requests[1].body.slice(0,16));
  assert.notDeepEqual(requests[0].body.slice(21,86),requests[1].body.slice(21,86));
});
test('invalid destinations, recipient keys, TTL and oversized payload cannot issue a request',async()=>{
  let requests=0;
  const {options,job}=fixture(async()=>{++requests;return new Response(null,{status:410});});
  const transport=await createWebPushTransport(options);
  await assert.rejects(transport.deliver({...job,subscription:{...job.subscription,endpoint:'https://localhost/secret'}}));
  await assert.rejects(transport.deliver({...job,subscription:{...job.subscription,keys:{}}}));
  await assert.rejects(transport.deliver({...job,ttl:0}));
  await assert.rejects(transport.deliver({...job,payload:'a'.repeat(3073)}));
  assert.equal(requests,0);
  assert.equal(await transport.deliver(job),410);
  assert.equal(requests,1);
});
test('mismatched VAPID keys and malformed contact fail before any send',async()=>{
  const {options}=fixture(()=>assert.fail('unexpected request'));
  const other=fixture().options;
  await assert.rejects(createWebPushTransport({...options,privateKey:other.privateKey}));
  await assert.rejects(createWebPushTransport({...options,subject:'https://credentials@example.com/'}));
});
