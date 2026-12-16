import test from 'node:test';import assert from 'node:assert/strict';
import {TVPlayer} from './tv-player.mjs';
const flush=()=>new Promise(resolve=>setImmediate(resolve));
class Element {
 constructor(tag){this.tagName=tag;this.children=[];this.muted=true;this.paused=true;this.currentTime=0;}
 append(n){this.children.push(n);}
 replaceChildren(...children){this.children=children;}
 setAttribute(name,value){this[name]=value;}
 removeAttribute(name){delete this[name];}
 play(){this.paused=false;this.onplaying?.();return Promise.resolve();}
 pause(){this.paused=true;this.onpause?.();}
 load(){}
 canPlayType(){return '';}
}
function environment(t){
 t.mock.timers.enable({apis:['setTimeout','setInterval','Date'],now:1000000});
 const originals=Object.fromEntries(['document','window','YT','Hls','location'].map(k=>[k,globalThis[k]]));
 const instances=[];
 class YouTube {
  constructor(iframe,{events}){this.iframe=iframe;this.events=events;this.data={isLive:true,video_id:'abcdefghijk'};this.muted=true;this.time=0;instances.push(this);}
  getVideoData(){return this.data;}getPlayerState(){return this.state??-1;}getCurrentTime(){return this.time;}setVolume(v){this.volume=v;}mute(){this.muted=true;}unMute(){this.muted=false;}isMuted(){return this.muted;}
  playVideo(){this.played=true;}pauseVideo(){this.paused=true;}destroy(){this.destroyed=true;}
 }
 globalThis.document={createElement:tag=>new Element(tag)};globalThis.window={YT:{Player:YouTube}};globalThis.YT=window.YT;globalThis.location={origin:'https://argus.example'};
 t.after(()=>{for(const [key,value] of Object.entries(originals))if(value===undefined)delete globalThis[key];else globalThis[key]=value;t.mock.timers.reset();});
 return instances;
}
const source={id:'official',type:'youtube',channelId:'UCabcdefghijklmnopqrstuv'};
const channel={id:'news',name:'News',sources:[source]};
function player(t,overrides={}){const states=[];const p=new TVPlayer({host:new Element('div'),channel:structuredClone(channel),onState:s=>states.push(s),...overrides});t.after(()=>p.destroy());return {p,states};}
test('autoplay already running before API readiness still confirms LIVE',async t=>{
 const instances=environment(t),{states}=player(t);await flush();instances[0].state=1;instances[0].events.onReady();
 assert.equal(states.at(-1).status,'LIVE');
});
test('explicit source choice cancels pending recovery and connects the selected source',async t=>{
 const instances=environment(t),{p}=player(t,{channel:{...channel,sources:[source,{...source,id:'candidate',candidateVideoId:'abcdefghijk'}]}});await flush();
 instances[0].events.onError({data:5});p.selectSource('candidate');await flush();
 assert.match(instances[1].iframe.src,/embed\/abcdefghijk/);assert.equal(instances[0].destroyed,true);
 t.mock.timers.tick(4000);await flush();assert.equal(instances.length,2);
});
test('two wall players are independent; switching one destroys only its own instance',async t=>{
 const instances=environment(t),a=player(t),b=player(t);await flush();assert.equal(instances.length,2);
 instances[0].events.onReady();instances[1].events.onReady();assert.ok(instances.every(i=>i.muted));
 instances[0].events.onStateChange({data:1});assert.equal(a.states.at(-1).status,'LIVE');assert.equal(b.states.at(-1).status,'CONNECTING');
 a.p.destroy();assert.equal(instances[0].destroyed,true);assert.notEqual(instances[1].destroyed,true);
});
test('a finished broadcast is never accepted as LIVE',async t=>{
 const instances=environment(t),{p,states}=player(t);await flush();instances[0].data.isLive=false;instances[0].events.onStateChange({data:1});
 assert.equal(states.some(s=>s.status==='LIVE'),false);assert.equal(instances[0].destroyed,true);assert.equal(p.health.status,'RECONNECTING');
});
test('ending a fresh fixed live ID retries the channel resolver, never the recording',async t=>{
 const instances=environment(t),{p}=player(t,{channel:{...channel,sources:[{...source,videoId:'abcdefghijk',verifiedLiveAt:new Date().toISOString()}]}});await flush();
 assert.match(instances[0].iframe.src,/embed\/abcdefghijk/);instances[0].events.onStateChange({data:0});
 t.mock.timers.tick(4000);await flush();assert.match(instances[1].iframe.src,/embed\/live_stream\?/);assert.match(instances[1].iframe.src,/channel=UC/);
});
test('embed restriction terminates retries and exposes RESTRICTED',async t=>{
 const instances=environment(t),{p,states}=player(t);await flush();instances[0].events.onError({data:150});
 t.mock.timers.tick(200000);await flush();assert.equal(instances.length,1);assert.equal(states.at(-1).status,'RESTRICTED');assert.equal(p.health.attempt,0);
});
test('autoplay denial waits for user and does not repeatedly reconnect',async t=>{
 const instances=environment(t),{states}=player(t);await flush();instances[0].events.onAutoplayBlocked();t.mock.timers.tick(200000);
 assert.equal(instances.length,1);assert.equal(states.at(-1).status,'WAITING');
});
test('late callbacks from replaced players cannot overwrite the active channel',async t=>{
 const instances=environment(t),{p,states}=player(t);await flush();const old=instances[0];p.retry();await flush();old.events.onError({data:150});
 assert.equal(states.at(-1).status,'CONNECTING');instances[1].events.onStateChange({data:1});assert.equal(states.at(-1).status,'LIVE');
});
test('unknown live metadata pauses video rather than playing an unverified recording',async t=>{
 const instances=environment(t),{states}=player(t);await flush();instances[0].data={};instances[0].events.onStateChange({data:1});
 assert.equal(instances[0].paused,true);assert.equal(states.at(-1).status,'UNKNOWN');
});
test('reviewed broadcaster video IDs still require live playback and expire when ended',async t=>{
 const instances=environment(t),{p,states}=player(t,{channel:{...channel,sources:[{...source,candidateVideoId:'abcdefghijk'}]}});await flush();
 assert.match(instances[0].iframe.src,/embed\/abcdefghijk/);instances[0].data={};instances[0].events.onStateChange({data:1});
 assert.equal(states.at(-1).status,'UNKNOWN');assert.equal(instances[0].paused,true);
 instances[0].events.onStateChange({data:0});t.mock.timers.tick(4000);await flush();
 assert.match(instances[1].iframe.src,/embed\/live_stream\?/);assert.equal(p.sources[0].candidateVideoId,undefined);
});
test('muting and native YouTube audio intent are exposed to the wall controller',async t=>{
 const instances=environment(t);let intent=0;const {p}=player(t,{onAudioIntent:()=>intent++});await flush();
 p.setAudio(false,35);assert.equal(instances[0].muted,false);assert.equal(instances[0].volume,35);
 p.setAudio(true);instances[0].muted=false;t.mock.timers.tick(500);assert.equal(intent,1);
});
test('HLS VOD is rejected even if the manifest is valid',async t=>{
 environment(t);let hls;
 class Hls {static isSupported(){return true;}static Events={ERROR:'error',LEVEL_LOADED:'level',MANIFEST_PARSED:'manifest'};
 constructor(){hls=this;this.events={};}on(k,fn){this.events[k]=fn;}attachMedia(){}loadSource(){}destroy(){this.destroyed=true;}}
 globalThis.Hls=Hls;window.Hls=Hls;
 const {states}=player(t,{channel:{...channel,sources:[{id:'hls',type:'hls',url:'https://publisher.example/live.m3u8'}]}});await flush();
 hls.events.level(null,{details:{live:false}});assert.equal(hls.destroyed,true);assert.equal(states.at(-1).status,'RECONNECTING');
});

const rutube={id:'test-rutube',type:'iframe',url:'https://rutube.ru/play/embed/'+'a'.repeat(32)};
function frameHarness(t,source=rutube){
 environment(t);
 const listeners=new Set(),posts=[],successes=[];
 window.addEventListener=(type,fn)=>{if(type==='message')listeners.add(fn);};
 window.removeEventListener=(type,fn)=>{if(type==='message')listeners.delete(fn);};
 const {p,states}=player(t,{channel:{...channel,sources:[source]},onSuccess:id=>successes.push(id)});
 const frame=p.host.children[0];
 frame.contentWindow={postMessage:(data,origin)=>posts.push({...JSON.parse(data),origin})};
 const send=(data,overrides={})=>{for(const fn of listeners)fn({origin:'https://rutube.ru',source:frame.contentWindow,data,...overrides});};
 return {p,states,frame,send,posts,listeners,successes};
}
test('RUTUBE accepts only current frame messages and needs both live metadata and playback',t=>{
 const {p,states,frame,send,posts,listeners,successes}=frameHarness(t);
 assert.match(frame.allow,/autoplay/);assert.equal(listeners.size,1);
 send('bad JSON');send('null');send({type:'player:ready'},{origin:'https://rutube.ru.example.com'});
 send({type:'player:ready'},{source:{}});assert.deepEqual(posts,[]);
 send(JSON.stringify({type:'player:ready'}));
 assert.deepEqual(posts.map(x=>x.type),['player:mute']);
 assert.equal(states.at(-1).status,'BUFFERING');
 send({type:'player:changeState',data:{state:'playing'}});
 const metadata={type:'player:playOptionsLoaded',data:{is_livestream:true}};
 send(metadata,{source:{}});send(metadata,{origin:'https://elsewhere.example'});assert.equal(successes.length,0);
 send(metadata);send(metadata);assert.deepEqual(successes,[rutube.id]);
 assert.equal(states.at(-1).status,'LIVE');
 p.setAudio(false,32);assert.equal(posts.at(-2).data.volume,0.32);assert.equal(posts.at(-1).type,'player:unMute');
 assert.ok(posts.every(m=>m.origin==='https://rutube.ru'));
 t.mock.timers.tick(90000);assert.equal(states.at(-1).status,'LIVE');
 send({type:'player:changeState',data:{state:'paused'}});assert.equal(states.at(-1).status,'PAUSED');
 send({type:'player:playComplete'});assert.equal(states.at(-1).status,'OFFLINE');assert.equal(listeners.size,0);
});
test('RUTUBE does not count a recording or a different channel as live',t=>{
 const {states,send,successes}=frameHarness(t);
 send({type:'player:changeState',data:{state:'playing'}});
 send({type:'player:playOptionLoaded',data:{is_live:false}});
 assert.equal(states.at(-1).status,'RESTRICTED');assert.equal(successes.length,0);
});
test('mismatched RUTUBE video is stopped even from the right window',t=>{
 const {states,send,successes}=frameHarness(t);
 send({type:'player:ready',data:{videoId:'b'.repeat(32)}});
 assert.equal(states.at(-1).status,'RESTRICTED');assert.equal(successes.length,0);
});
test('RUTUBE timeout is actionable, manual retry ignores old frames, and destroy clears listeners',t=>{
 const {p,states,frame,send,listeners}=frameHarness(t);
 t.mock.timers.tick(25000);const fallback=p.host.children[0];
 assert.notEqual(frame,fallback);assert.equal(states.at(-1).status,'RECONNECTING');
 assert.equal(new URL(fallback.src).searchParams.get('q'),'360');
 t.mock.timers.tick(25000);assert.equal(states.at(-1).status,'OFFLINE');assert.match(states.at(-1).reason,/Оновити/);
 assert.equal(p.host.children[0],fallback);p.retry();assert.equal(listeners.size,1);assert.notEqual(fallback,p.host.children[0]);
 assert.equal(p.host.children[0].src,rutube.url);
 send({type:'player:ready'});assert.equal(states.at(-1).status,'CONNECTING');
 p.destroy();const n=states.length;t.mock.timers.tick(90000);assert.equal(states.length,n);assert.equal(listeners.size,0);
});
test('a transient RUTUBE error preserves provider controls and accepts recovery in the same frame',t=>{
 const {p,states,frame,send,successes}=frameHarness(t);
 send({type:'player:ready'});
 send({type:'player:error',data:{message:'untrusted provider detail'}});
 assert.equal(states.at(-1).status,'OFFLINE');assert.doesNotMatch(states.at(-1).reason,/untrusted/);
 assert.equal(p.host.children[0],frame);assert.equal(p.health.attempt,0);
 send({type:'player:changeState',data:{state:'playing'}});
 assert.equal(states.at(-1).status,'PLAYING');assert.equal(successes.length,0);
 send({type:'player:playOptionsLoaded',data:{is_livestream:true}});
 assert.equal(states.at(-1).status,'LIVE');assert.deepEqual(successes,[rutube.id]);
});
function nativePlayer(t){
 environment(t);
 const successes=[];
 const native={...rutube,nativeControls:true};
 return {...player(t,{channel:{...channel,sources:[native]},onSuccess:s=>successes.push(s)}),successes};
}
test('native TV opens on demand and frame load cannot count as LIVE',t=>{
 const {p,states,successes}=nativePlayer(t);
 assert.equal(p.host.children.length,0);assert.equal(states.at(-1).status,'CHOICE');
 p.launchNative();const [frame]=p.host.children;
 assert.equal(states.at(-1).status,'CONNECTING');assert.doesNotMatch(frame.allow,/autoplay/);
 frame.onload();t.mock.timers.tick(90000);
 assert.equal(p.host.children[0],frame);assert.equal(states.at(-1).status,'EXTERNAL');
 assert.deepEqual(successes,[]);assert.equal(p.health.lastSuccess,null);
 p.retry();assert.equal(states.at(-1).status,'CHOICE');assert.equal(p.host.children.length,0);
});
test('a stalled nested player returns to alternatives, with a working retry and no retry loop',t=>{
 const {p,states,successes}=nativePlayer(t);
 p.launchNative();const oldLoad=p.host.children[0].onload;
 t.mock.timers.tick(14999);assert.equal(states.at(-1).status,'CONNECTING');
 t.mock.timers.tick(1);assert.equal(states.at(-1).status,'OFFLINE');assert.equal(p.host.children.length,0);
 oldLoad();t.mock.timers.tick(90000);assert.equal(states.at(-1).status,'OFFLINE');
 p.launchNative();const [next]=p.host.children;
 next.onerror();assert.equal(p.host.children.length,0);assert.equal(states.at(-1).status,'OFFLINE');
 p.launchNative();p.host.children[0].onload();assert.equal(states.at(-1).status,'EXTERNAL');
 assert.deepEqual(successes,[]);
});
test('cancelling or switching a native frame discards its delayed callbacks and timers',t=>{
 const {p,states}=nativePlayer(t);
 p.launchNative();const load=p.host.children[0].onload;
 p.retry();load();t.mock.timers.tick(20000);assert.equal(states.at(-1).status,'CHOICE');
 p.launchNative();const error=p.host.children[0].onerror;
 p.destroy();const count=states.length;error();p.launchNative();t.mock.timers.tick(90000);
 assert.equal(states.length,count);assert.equal(p.host.children.length,0);
});
test('Rumble offers user-initiated playback without asserting LIVE',t=>{
 const {p,frame,states,successes}=frameHarness(t,{id:'rumble',type:'iframe',url:'https://rumble.com/embed/v33aw1a/?pub=4'});
 t.mock.timers.tick(90000);assert.equal(p.host.children[0],frame);assert.equal(successes.length,0);
 assert.equal(states.at(-1).status,'EXTERNAL');assert.match(states.at(-1).reason,/Rumble/);
});

test('ready without video triggers one play request then one 360p retry and a finite timeout',t=>{
 const {p,states,frame,send,posts,listeners}=frameHarness(t);
 send({type:'player:ready'});t.mock.timers.tick(3900);
 assert.deepEqual(posts.map(m=>m.type),['player:mute']);
 send({type:'player:ready'});t.mock.timers.tick(200);
 assert.deepEqual(posts.map(m=>m.type),['player:mute','player:mute','player:play']);
 t.mock.timers.tick(20900);
 const next=p.host.children[0];assert.notEqual(next,frame);assert.equal(listeners.size,1);
 const url=new URL(next.src);assert.equal(url.searchParams.get('q'),'360');assert.equal(url.origin,'https://rutube.ru');
 next.contentWindow={postMessage(){}};
 send({type:'player:ready'},{source:next.contentWindow});
 send({type:'player:changeState',data:{state:'playing'}}); // old frame
 assert.equal(states.at(-1).status,'BUFFERING');
 t.mock.timers.tick(25000);assert.equal(states.at(-1).status,'OFFLINE');
 t.mock.timers.tick(300000);assert.equal(p.host.children[0],next);
 send({type:'player:changeState',data:{state:'playing'}},{source:next.contentWindow});
 assert.equal(states.at(-1).status,'PLAYING');
});
test('clock progress can confirm playback without a state event, frozen timestamps cannot extend playback',t=>{
 const {p,frame,send,states,posts,successes}=frameHarness(t);
 send({type:'player:ready'});
 const time=time=>send({type:'player:currentTime',data:{time}});
 time(0);time(0);time(null);time(-1);assert.equal(states.at(-1).status,'BUFFERING');
 time(0.5);assert.equal(states.at(-1).status,'PLAYING');assert.equal(successes.length,0);
 for(let i=1;i<=5;i++){t.mock.timers.tick(20000);time(i);}
 assert.equal(frame,p.host.children[0]);assert.deepEqual(posts.map(m=>m.type),['player:mute']);
 t.mock.timers.tick(27000);time(5);send({type:'player:changeState',data:{state:'playing'}});
 t.mock.timers.tick(8000);assert.notEqual(frame,p.host.children[0]);assert.equal(states.at(-1).status,'RECONNECTING');
});
test('native pause cancels startup and stall timers and never forces play',t=>{
 const {p,frame,send,states,posts}=frameHarness(t);
 send({type:'player:ready'});send({type:'player:changeState',data:{state:'paused'}});
 send({type:'player:currentTime',data:{time:2}});send({type:'player:currentTime',data:{time:3}});
 t.mock.timers.tick(300000);assert.equal(p.host.children[0],frame);
 assert.equal(states.at(-1).status,'PAUSED');assert.deepEqual(posts.map(m=>m.type),['player:mute']);
});
test('no retries or automatic play over a provider error',t=>{
 const {p,frame,send,states,posts}=frameHarness(t);
 send({type:'player:ready'});send({type:'player:error'});send({type:'player:changeState',data:{state:'stopped'}});
 t.mock.timers.tick(300000);assert.equal(p.host.children[0],frame);assert.equal(states.at(-1).status,'OFFLINE');
 assert.deepEqual(posts.map(m=>m.type),['player:mute']);
});
test('a pre-roll is never attributed to the broadcast or interrupted by recovery',t=>{
 const {p,frame,send,states,successes,posts}=frameHarness(t);
 send({type:'player:ready'});send({type:'player:playOptionsLoaded',data:{is_live:true}});
 send({type:'player:adStart'});send({type:'player:changeState',data:{state:'playing'}});
 for(const time of [1,2])send({type:'player:currentTime',data:{time}});
 t.mock.timers.tick(50000);assert.equal(p.host.children[0],frame);assert.equal(successes.length,0);
 assert.deepEqual(posts.map(m=>m.type),['player:mute']);
 send({type:'player:adEnd'});send({type:'player:changeState',data:{state:'playing'}});
 assert.equal(states.at(-1).status,'LIVE');assert.equal(successes.length,1);
});
test('manual 360p starts once on the same URL, retaining all original playback options',t=>{
 const src={...rutube,url:rutube.url+'?autoplay=true&autostartmute=true&getPlayOptions=is_live,video_id'};
 const {p,frame,send,posts}=frameHarness(t,src);
 send({type:'player:ready'});p.retryLowQuality();
 const next=p.host.children[0];const url=new URL(next.src);
 assert.notEqual(frame,next);assert.equal(url.searchParams.get('q'),'360');
 assert.equal(url.pathname,new URL(src.url).pathname);
 for(const [k,v] of new URL(src.url).searchParams)assert.equal(url.searchParams.get(k),v);
 t.mock.timers.tick(100000);assert.equal(p.host.children[0],next);assert.deepEqual(posts.map(m=>m.type),['player:mute']);
});
