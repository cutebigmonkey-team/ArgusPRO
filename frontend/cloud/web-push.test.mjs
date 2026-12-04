import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import {createDevicePush,decodeApplicationKey,createMobilePushPrompt,mobileDevice} from './web-push.mjs';

const public_key=Buffer.concat([Buffer.from([4]),Buffer.alloc(64,23)]).toString('base64url');
const config={ready:true,public_key};
const endpoint='https://push.fixture.invalid/device-a';
function fixture({server=async()=>({}),device=()=>({}),apple=false,standalone=false,permission='default',workerVersion=1}={}) {
  const calls=[], close=[];
  let attached=null, subscribeCalls=0, disconnects=0;
  const sub={
    endpoint,toJSON:()=>({endpoint,keys:{p256dh:'fixture',auth:'fixture'}}),
    async unsubscribe(){attached=null;disconnects++;return true;},
  };
  const registration={active:{postMessage(question,[port]){assert.equal(question,'argus-check-push-version');port.postMessage({argusPushVersion:workerVersion});}},pushManager:{
    async getSubscription(){return attached;},
    async subscribe(options){subscribeCalls++; assert.equal(options.userVisibleOnly,true);assert.equal(options.applicationServerKey.length,65);device(options);attached=sub;return sub;},
  },async getNotifications(){return ['argus-post-s1','unrelated'].map(tag=>({tag,close:()=>close.push(tag)}));}};
  const env={isSecureContext:true,Notification:{permission},PushManager:function(){},MessageChannel,
    navigator:{userAgent:apple?'iPhone':'Chromium',standalone,serviceWorker:{async getRegistration(){return registration;}}}};
  return {
    client:createDevicePush(async(action,data)=>{calls.push([action,data]);return server(action,data);},env),
    calls,close, attach(){attached=sub;}, env,
    counts:()=>({subscribeCalls,disconnects}),
  };
}
test('status never requests permission before app install and authentic backend readiness',async()=>{
  const mobile=fixture({apple:true,server:async()=>config});
  assert.equal(await mobile.client.check(),'install');
  assert.equal(await mobile.client.enable('uk'),'install');
  assert.deepEqual(mobile.calls,[]);
  const local=fixture({server:async()=>({ready:false,public_key})});
  assert.equal(await local.client.check(),'server');
  assert.equal(await local.client.enable('uk'),'server');
  assert.equal(local.counts().subscribeCalls,0);
  const blocked=fixture({permission:'denied',server:async()=>config});
  assert.equal(await blocked.client.check(),'denied');
  assert.deepEqual(blocked.calls,[]);
  const oldWorker=fixture({workerVersion:0,server:async()=>config});
  assert.equal(await oldWorker.client.check(),'worker');
  assert.deepEqual(oldWorker.calls,[]);
  const authenticated=fixture({server:async()=>config});
  assert.equal(await authenticated.client.check({eligible:false}),'account');
  assert.deepEqual(authenticated.calls,[]);
  assert.equal(decodeApplicationKey('%%%'),null);
  assert.equal(decodeApplicationKey(Buffer.alloc(65).toString('base64url')),null);
});
test('press initiates the permission-capable subscribe synchronously; only server receipts activate or remove the subscription',async()=>{
  const f=fixture({apple:true,standalone:true,server:async(action,data)=>{
    if(action==='config')return config;
    if(action==='subscribe'){assert.equal(data.subscription.endpoint,endpoint);assert.equal(data.language,'uk');return {active:true};}
    if(action==='status')return {active:true};
    if(action==='unsubscribe'){assert.equal(data.endpoint,endpoint);return {active:false};}
  }});
  assert.equal(await f.client.check(),'ready');
  const enabling=f.client.enable('arbitrary');
  assert.equal(f.counts().subscribeCalls,1,'subscribe was called before yielding the gesture');
  assert.equal(await enabling,'active');
  assert.equal(await f.client.check(),'active');
  assert.equal(await f.client.disable(),'ready');
  assert.deepEqual(f.counts(),{subscribeCalls:1,disconnects:1});
  assert.deepEqual(f.calls.map(([action])=>action),['config','subscribe','config','status','unsubscribe']);
});
test('missing receipt drops an orphan; combined polling never claims delivery; explicit logout clears local subscription and old private notices',async()=>{
  const f=fixture({server:async action=>action==='config'?config:{}});
  await f.client.check();
  assert.equal(await f.client.enable('en'),'error');
  assert.equal(f.counts().disconnects,1);
  f.attach();
  await f.client.revokeOnLogout();
  assert.equal(f.counts().disconnects,2);
  assert.deepEqual(f.close,['argus-post-s1']);
  assert.equal(f.client.state(),'idle');
});
test('worker push uses fixed generic lock-screen copy and exact same-origin post; arbitrary links and text ignored',async()=>{
  const handlers={}, shown=[], opened=[], focus=[];
  let sameOrigin=[];
  const self={
    addEventListener:(type,fn)=>handlers[type]=fn,
    location:{origin:'https://argus.fixture.invalid'},
    registration:{scope:'https://argus.fixture.invalid/',showNotification:(title,options)=>{shown.push({title,options});}},
    clients:{async matchAll(){return sameOrigin;},async openWindow(url){opened.push(url);}},
  };
  vm.runInNewContext(await readFile(new URL('./sw.js',import.meta.url),'utf8'),{self,URL});
  let handshake;handlers.message({data:'argus-check-push-version',ports:[{postMessage:value=>handshake=value}]});
  assert.equal(handshake.argusPushVersion,1);
  let wait;
  const ev=(data)=>({data,waitUntil:p=>{wait=p;}});
  handlers.push(ev({json:()=>({version:1,type:'verified_post',id:'telegram:example/42',language:'uk',body:'private',url:'https://evil.fixture.invalid'})}));
  await wait;
  const {title,options}=shown[0];
  assert.equal(title,'ARGUS');assert.equal(options.body,'Нова публікація в ARGUS.');
  assert.equal(options.tag,'argus-post-telegram:example/42');assert.equal(options.renotify,false);
  assert.equal(options.data.argusPush,true);assert.equal(Object.keys(options.data).length,2);
  handlers.push(ev({json(){throw new Error('bad payload');}}));await wait;
  assert.match(shown[1].options.body,/Надійшло/);
  let closed=0;const notification={data:options.data,close(){closed++;}};
  handlers.notificationclick({...ev(),notification});await wait;
  assert.deepEqual(opened,['https://argus.fixture.invalid/#/feed?notice=telegram%3Aexample%2F42']);
  sameOrigin=[{url:'https://evil.fixture.invalid/',focus:()=>focus.push('evil')},{url:'https://argus.fixture.invalid/#/comments',navigate:async url=>{assert.equal(url,opened[0]);return {focus:()=>focus.push('argus')};}}];
  handlers.notificationclick({...ev(),notification});await wait;
  assert.equal(closed,2);assert.deepEqual(focus,['argus']);assert.equal(opened.length,1);
});

function mobilePromptFixture({ua='Android',state='ready',enabled='active'}={}){
  const stored=new Map(),seen=[],buttons=()=>body.children[0]?.children[2].children||[];
  let checked=0, called=0,now=1740000000000;
  function element(tag){
    return {tag,children:[],attrs:{},append(...children){this.children.push(...children);for(const c of children)if(typeof c==='object')c.parent=this;},
      remove(){this.parent.children=this.parent.children.filter(c=>c!==this);},setAttribute(k,v){this.attrs[k]=v;}};
  }
  const body=element('body');
  const env={navigator:{userAgent:ua},document:{body,createElement:element},
    localStorage:{getItem:k=>stored.get(k),setItem:(k,v)=>stored.set(k,v)}};
  const device={check({eligible}){assert.equal(eligible,true);checked++;return Promise.resolve(state);},
    enable(lang){called++;seen.push(lang);return Promise.resolve(enabled);}};
  return {body,buttons,env,device,seen,counts:()=>[checked,called],advance:ms=>{now+=ms;},
    change:next=>{state=next;}, get prompt(){return createMobilePushPrompt(device,{env,clock:()=>now});}};
}
test('mobile login offers explicit device permission, never automatically opens it or repeats a dismissed prompt',async()=>{
  const f=mobilePromptFixture();
  const optIn=f.prompt;
  await optIn.offer({eligible:false});
  assert.deepEqual(f.counts(),[0,0]);
  await optIn.offer({eligible:true});
  assert.deepEqual(f.counts(),[1,0]);
  assert.equal(f.buttons()[0].textContent,'Дозволити сповіщення');
  f.buttons()[0].onclick();
  assert.deepEqual(f.counts(),[1,1],'subscribe begins in the tap handler');
  await Promise.resolve();
  assert.equal(f.body.children.length,0);
  await optIn.offer({eligible:true});f.buttons()[1].onclick();
  await f.prompt.offer({eligible:true});assert.equal(f.body.children.length,0);
  f.advance(4*86400*1000);
  await f.prompt.offer({eligible:true});
  assert.equal(f.body.children.length,1);
});
test('iPhone install guidance and actual consent are separate; iPad desktop UA is still detected',async()=>{
  const f=mobilePromptFixture({ua:'iPhone',state:'install'});
  await f.prompt.offer({eligible:true});
  assert.match(f.body.children[0].children[1].textContent,/На початковий екран/);
  assert.equal(f.buttons().length,1);
  f.buttons()[0].onclick();
  f.change('ready');
  await f.prompt.offer({eligible:true,language:'en'});
  assert.equal(f.buttons()[0].textContent,'Allow notifications');
  f.buttons()[0].onclick();await Promise.resolve();
  assert.deepEqual(f.seen,['en']);
  assert.equal(mobileDevice({navigator:{platform:'MacIntel',maxTouchPoints:5}}),true);
});
test('desktop, unready gateway, and a signed-out pending check never offer phone enrollment',async()=>{
  const desktop=mobilePromptFixture({ua:'Chrome Windows'});await desktop.prompt.offer({eligible:true});
  assert.deepEqual(desktop.counts(),[0,0]);
  const unavailable=mobilePromptFixture({state:'server'});await unavailable.prompt.offer({eligible:true});
  assert.equal(unavailable.body.children.length,0);
  let resolve;
  const f=mobilePromptFixture();
  const p=createMobilePushPrompt({check:()=>new Promise(r=>{resolve=r;})},{env:f.env});
  const pending=p.offer({eligible:true});p.close();resolve('ready');await pending;
  assert.equal(f.body.children.length,0);
});
