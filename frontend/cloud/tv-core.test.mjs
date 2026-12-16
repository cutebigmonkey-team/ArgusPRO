import test from 'node:test';import assert from 'node:assert/strict';import fs from 'node:fs';
import {StreamHealth,validateCatalog,normalizePreferences,matchesChannel,mergeHealth} from './tv-core.mjs';
const catalog=JSON.parse(fs.readFileSync(new URL('./tv-catalog.json',import.meta.url),'utf8'));
test('all 58 candidates have official URLs and verified source identities',()=>{
 const channels=validateCatalog(catalog);assert.equal(channels.length,58);assert.equal(new Set(channels.map(c=>c.id)).size,58);
 assert.equal(channels.some(c=>c.sources.some(s=>s.videoId)),false);
 assert.equal(channels.every(c=>c.processingAllowed===false),true);
});
test('preferences reject unknown channels, preserve empty slots, cap saved walls',()=>{
 const p=normalizePreferences({layout:16,slots:['bad','sky',null],favorites:['sky','bad','sky'],volume:900},catalog.channels);
 assert.equal(p.slots[0],null);assert.equal(p.slots[1],'sky');assert.equal(p.slots[2],null);assert.equal(p.volume,100);assert.deepEqual(p.favorites,['sky']);
});
test('search supports Ukrainian case and region/favorite filters',()=>{
 const channel=catalog.channels.find(c=>c.id==='suspilne');assert.ok(matchesChannel(channel,'СУСПІЛЬНЕ','Україна'));
 assert.ok(matchesChannel(channel,'україн','Обрані канали',['suspilne']));assert.equal(matchesChannel(channel,'','США'),false);
});
function harness(){let time=0,id=0;const jobs=new Map(),events=[],reconnects=[];
 const h=new StreamHealth({emit:e=>events.push(e),reconnect:()=>reconnects.push(time),now:()=>time,random:()=>0,
  setTimer:(f,ms)=>{jobs.set(++id,{f,ms});return id;},clearTimer:id=>jobs.delete(id)});
 return {h,jobs,events,reconnects,tick(){const [id,job]=jobs.entries().next().value;jobs.delete(id);time+=job.ms;job.f();},advance(ms){time+=ms;}};}
test('browser timers retain Window receiver instead of the StreamHealth instance',()=>{
 const originalSet=globalThis.setTimeout,originalClear=globalThis.clearTimeout;let cleared=false;
 try {
  globalThis.setTimeout=function(){assert.equal(this,globalThis);return 17;};
  globalThis.clearTimeout=function(){assert.equal(this,globalThis);cleared=true;};
  const h=new StreamHealth({emit:()=>{},reconnect:()=>{}});h.failure('network');h.dispose();assert.ok(cleared);
 }finally{globalThis.setTimeout=originalSet;globalThis.clearTimeout=originalClear;}
});
test('recovery has exponential backoff and finite circuit breaker',()=>{const x=harness();const waits=[];
 for(let i=0;i<6;i++){x.h.failure('network');waits.push([...x.jobs.values()][0].ms);x.h.failure('duplicate');assert.equal(x.jobs.size,1);x.tick();}
 x.h.failure('still offline');assert.deepEqual(waits,[2000,4000,8000,16000,32000,60000]);assert.equal(x.jobs.size,0);assert.equal(x.h.status,'OFFLINE');
 x.h.manual();assert.equal(x.h.attempt,0);assert.equal(x.reconnects.length,7);
});
test('brief playing cannot replenish retry budget; two stable minutes can',()=>{const x=harness();x.h.failure('network');x.tick();x.h.connected();assert.equal(x.h.attempt,1);
 x.advance(120001);x.h.progress();assert.equal(x.h.attempt,0);});
test('restriction does not reload and unmount cancels late retries',()=>{const x=harness();x.h.failure('geo',{restricted:true});assert.equal(x.jobs.size,0);assert.equal(x.h.status,'RESTRICTED');
 x.h.failure('network');x.h.dispose();assert.equal(x.jobs.size,0);x.h.connected();assert.equal(x.h.status,'RECONNECTING');});
test('stale and cross-channel metadata never selects a video',()=>{
 const channels=catalog.channels.filter(c=>c.sources.length),c=channels[0];const now=Date.now();
 const snapshot={format:'argus-tv-health-v1',checkedAt:new Date(now).toISOString(),channels:[{id:c.id,channelId:'wrong',status:'LIVE',videoId:'abcdefghijk',checkedAt:new Date(now).toISOString()}]};
 assert.equal(mergeHealth(channels,snapshot,now)[0].sources[0].videoId,undefined);
 snapshot.channels[0].channelId=c.sources[0].channelId;snapshot.checkedAt=new Date(now-21*60000).toISOString();
 assert.equal(mergeHealth(channels,snapshot,now)[0].sources[0].videoId,undefined);
 snapshot.checkedAt=new Date(now).toISOString();assert.equal(mergeHealth(channels,snapshot,now)[0].sources[0].videoId,'abcdefghijk');
});

test('Russian TV entries use reviewed player URLs or a watch link when embedding is restricted',()=>{
 const group=validateCatalog(catalog).filter(c=>c.region==='Росія');
 assert.equal(group.length,8);
 const urls=new Set();
 for(const c of group){
  assert.equal(c.processingAllowed,false);assert.notEqual(c.status,'LIVE');
  if(c.id==='1tv'){
   assert.equal(c.status,'RESTRICTED');assert.equal(c.sources.length,0);
   assert.match(c.watchUrl,/^https:\/\/rutube\.ru\/live\/video\/[a-f0-9]{32}\/$/);
   continue;
  }
  assert.equal(c.sources.length,1);const [s]=c.sources;
  assert.equal(s.type,'iframe');assert.ok(Number.isFinite(Date.parse(s.reviewedAt)));
  const url=new URL(s.url);urls.add(url.pathname);
  if(c.id==='rt'){
   assert.equal(url.origin,'https://rumble.com');assert.equal(url.pathname,'/embed/v33aw1a/');
   assert.equal(c.languageCode,'en');continue;
  }
  assert.equal(url.origin,'https://rutube.ru');assert.match(url.pathname,/^\/play\/embed\/[a-f0-9]{32}$/);
  assert.equal(s.evidenceUrl,'https://rutube.ru/live/video/'+url.pathname.split('/')[3]+'/');
  assert.equal(url.searchParams.get('autostartmute'),'true');
  if(c.id==='rentv'){
   assert.equal(s.nativeControls,true);
   assert.equal(c.newsUrl,'https://rutube.ru/feeds/rentv/news/');
   assert.ok(!c.sources.some(src=>src.url===c.newsUrl||src.evidenceUrl===c.newsUrl));
  }
  else assert.match(url.searchParams.get('getPlayOptions'),/is_livestream/);
 }
 assert.equal(urls.size,7);
});
test('TV embeds grant only player paths in frame-src',()=>{
 const html=fs.readFileSync(new URL('./workspace.html',import.meta.url),'utf8');
 const csp=html.match(/Content-Security-Policy" content="([^"]+)"/)[1];
 const providers=csp.split(';').filter(d=>/rutube\.ru|rumble\.com/.test(d));
 assert.equal(providers.length,1);assert.match(providers[0].trim(),/^frame-src /);
 assert.deepEqual(providers[0].split(/\s+/).filter(s=>/rutube\.ru|rumble\.com/.test(s)),
  ['https://rutube.ru/play/embed/','https://rumble.com/embed/']);
});
