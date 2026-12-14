const {chromium,firefox,webkit}=require('playwright');
const fs=require('node:fs'), path=require('node:path'),crypto=require('node:crypto');
const base='https://mock.invalid';
const engines={chromium,firefox,webkit,chrome:chromium};
const paths=['/','/dsns','/sources','/comments','/keywords','/profile','/settings','/personalization','/help','/notifications','/argus-ai','/maps','/tv','/filters'];
const sizes=[[360,800],[390,844],[412,915],[768,1024],[1024,768],[1366,768],[1920,1080],[2560,1440],[3840,2160]];
const sha=s=>crypto.createHash('sha256').update(s).digest('hex');
function sample(){
 const now=Date.now(), names=['Міська редакція','Метеостанція','Транспорт міста','Освітній центр'];
 const messages=['Волонтери облаштували майданчик для навчання з першої допомоги. Заняття проводять у невеликих групах.','Погода в регіонах. У другій половині дня очікується короткочасний дощ, увечері проясниться.','Громадський транспорт повернувся до звичного розкладу. Оновлення стосуються чотирьох маршрутів.','У міській бібліотеці розпочалась реєстрація на заняття з цифрової грамотності.'];
 const arr=origin=>Array.from({length:70},(_,i)=>({id:origin+'-'+i,platform:['rss','telegram','youtube','facebook'][i%4],origin,files:[],source_name:(origin==='general'?names[i%4]:'Навчальна служба')+' · Демо',published_at:new Date(now-60000*(1+i)-(origin==='general'?0:30000)).toISOString(),text:messages[i%4]+' № '+(i+1),url:'https://example.invalid/demo/'+i,views:i*37,likes:i*3}));
 const payload=JSON.stringify({general:arr('general'),dsns:arr('dsns')});
 return {schema:1,head:{first:1,last:1,id:'fixturePage01',sha:sha('page')},generated_at:new Date(now).toISOString(),payload,sha256:sha(payload)};
}
async function launch(engine='chromium'){ return engines[engine].launch(engine==='chromium'?{executablePath:process.env.CHROME_PATH}:engine==='chrome'?{executablePath:process.env.CHROME_TEST}:{}); }
async function pageFor(browser,dir,options={}){
 const page=await browser.newPage({viewport:{width:1366,height:768},locale:'uk-UA',timezoneId:'Europe/Kyiv',serviceWorkers:'block',reducedMotion:'reduce',...options.viewport&&{viewport:options.viewport}});
 page.setDefaultTimeout(5500);
 const info={errors:[],warnings:[],calls:[],unexpected:[],logged:options.logged??true};
 const session={authenticated:true,account_id:'demo',username:'demo',email:'demo@dsns.gov.ua',session_token:'x'.repeat(43),expires_in:3600};
 page.on('pageerror',e=>info.errors.push(e.message));
 page.on('console',m=>{
  if(m.text().includes('Viewport argument key "interactive-widget" not recognized and ignored.')){
   info.warnings.push(m.text());return;
  }
  if(m.type()==='error'&& !/Failed to load resource|Preload|favicon/.test(m.text()))info.errors.push(m.text().slice(0,200))});
 await page.route(/^https?:/,async r=>{
  const u=new URL(r.request().url()), p=u.pathname;
  if(u.href==='https://accounts.google.com/gsi/client')return r.fulfill({contentType:'text/javascript',body:'window.google={accounts:{oauth2:{}}};'});
  if(u.href==='https://www.youtube.com/iframe_api')return r.fulfill({contentType:'text/javascript',body:'window.YT={Player:class {destroy(){}}};window.onYouTubeIframeAPIReady?.();'});
  if(u.origin!==base){info.unexpected.push(u.hostname);return r.fulfill({contentType:'text/html; charset=utf-8',body:'<!doctype html><meta charset="utf-8"><title>Демо</title>'});}
  if(p.startsWith('/api/')){
   info.calls.push(p); if(info.delay)await new Promise(resolve=>setTimeout(resolve,info.delay));
   if(info.offline)return r.abort('internetdisconnected');
   if(p==='/api/auth/logout'){info.logged=false;return r.fulfill({json:{authenticated:false}});}
   if(p==='/api/auth/login'){if(info.bad)return r.fulfill({status:401,json:{}});info.logged=true;}
   if(p==='/api/auth/resume'||p==='/api/auth/login')return r.fulfill(info.logged?{json:session}:{status:401,json:{}});
   if(p.includes('/api/auth/'))return r.fulfill({json:{ok:true}});
   if(p==='/api/drive/recent-feed')return r.fulfill({json:sample()});
   if(p==='/api/drive/list')return r.fulfill({json:{files:[]}});
   return r.fulfill({json:{file:null}});
  }
  const file=path.resolve(dir,'.'+(p==='/'?'/index.html':p));
  if(!file.startsWith(path.resolve(dir)+'/')||!fs.existsSync(file))return r.fulfill({status:404});
  if(p.endsWith('/config.js'))return r.fulfill({contentType:'text/javascript',body:'window.ARGUS_CLOUD_CONFIG='+JSON.stringify({authBaseUrl:base,folderId:'fakeFolder0001',clientId:'fake.apps.googleusercontent.com'})+';'});
  const types={'.css':'text/css','.js':'text/javascript','.mjs':'text/javascript','.wasm':'application/wasm','.svg':'image/svg+xml','.html':'text/html','.json':'application/json','.webmanifest':'application/manifest+json','.png':'image/png'};
  return r.fulfill({path:file,contentType:types[path.extname(file)]});
 });
 await page.addInitScript(()=>{
  if(!localStorage.getItem('argus:password-preferences:v1:demo'))localStorage.setItem('argus:password-preferences:v1:demo',JSON.stringify({version:'1',value:{pageSize:50,theme:'light'}}));
  window.measureUI={events:[],cls:0};
  const m=window.measureUI;
  const observe=(type,fn)=>{if(PerformanceObserver.supportedEntryTypes.includes(type))new PerformanceObserver(l=>l.getEntries().forEach(fn)).observe({type,buffered:true,durationThreshold:16});};
  observe('largest-contentful-paint',e=>m.lcp=e.startTime);
  observe('layout-shift',e=>{if(!e.hadRecentInput)m.cls+=e.value});
  observe('event',e=>{if(e.interactionId)m.events.push(e.duration)});
  const watch=new MutationObserver(()=>{const n=document.querySelectorAll('[data-argus-post-id]').length;if(n>=50){watch.disconnect();requestAnimationFrame(()=>requestAnimationFrame(()=>m.first50=performance.now()))}});
  watch.observe(document,{subtree:true,childList:true});
 });
 return {page,info};
}
async function visit(page,route){await page.goto(base+'/#'+route);await page.locator('#app-root:not([hidden]) .sidebar').waitFor({state:'attached'});await page.waitForTimeout(200);}
module.exports={base,launch,pageFor,visit,paths,sizes};
