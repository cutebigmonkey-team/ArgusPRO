// Isolated UI regression test. Synthetic identities and archive; NEVER packaged.
// Drive authorization and persistence have separate transport contract tests.
const http=require('node:http'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),evidence=path.resolve(root,'../.settings-qa');fs.mkdirSync(evidence,{recursive:true});
const fixture=`
import {createControlCenter} from '/control-center.mjs';
import {defaults} from '/preferences.mjs';
import {createWorkspaceData} from '/workspace-data.mjs';
const key='argus-isolated-ui-test';
const snapshot={updated_at:new Date().toISOString(),items:Array.from({length:120},(_,i)=>({id:'test-'+i,source_id:'one',source_name:'SYNTHETIC TEST SOURCE',origin:i<100?'general':'dsns',platform:'rss',text:'SYNTHETIC TEST publication '+i,published_at:'2026-11-05T10:00:00Z'}))};
let data=JSON.parse(localStorage.getItem(key)||'null')||{value:defaults(),version:null};
window.qa={fail:false,role:'owner',calls:[]};
const state={format:'argus-control-state-v1',updated_at:new Date().toISOString(),revision:0,config:{},audit:[],
 sources:[{id:'one',name:'SYNTHETIC TEST SOURCE',platform:'rss',enabled:true,priority:0,interval:300,retry_limit:3,retry_delay:60,failures:0,status:'no_new_posts',last_checked_at:new Date().toISOString(),last_success_at:new Date().toISOString()}],
 platforms:[{platform:'rss',enabled:true}],ai:{model:'jev-1.14.0',configured:true,enabled:true,concurrency:2,max_posts:16,interval:300},database:{status:'SYNTHETIC TEST'}};
const drive={readIdentity:async()=>({permissionId:'synthetic',displayName:'SYNTHETIC TEST ACCOUNT',emailAddress:'test@example.invalid',role:qa.role}),
 readPreferences:async()=>structuredClone(data),savePreferences:async(value,version)=>{if(qa.fail)throw new Error('TEST: network failure');if(version!==data.version)throw new Error('TEST: conflict');data={value:structuredClone(value),version:String(Number(data.version||0)+1)};localStorage.setItem(key,JSON.stringify(data));qa.calls.push('save');return structuredClone(data);},
 readMonitor:async()=>({runtime:{at:new Date().toISOString(),archive_posts:120,archive_write_failures_this_session:0}}),readControlState:async()=>structuredClone(state),
 submitControl:async c=>{qa.calls.push(c);const id='test-command-'+qa.calls.length;state.audit.push({id,status:'applied',detail:'TEST RECEIPT ONLY',revision:++state.revision});return id;}};
const control=createControlCenter(drive,{getSnapshot:()=>snapshot,logout:()=>{control.clear();document.getElementById('app-root').replaceChildren();document.getElementById('cloud-status').textContent='TEST: signed out';}});
window.ArgusCloud={authenticated:true,control,keywords:{mountSelect(s){s.replaceChildren(new Option('All test posts',''));},selectedWord:()=>'',mount(m){m.textContent='TEST keywords';}},
 response:createWorkspaceData(snapshot),logout:()=>{control.clear();document.getElementById('app-root').replaceChildren();},mountReports(){},mountComments(m){m.textContent="SYNTHETIC comments route mounted";}};
await control.load();await window.ArgusModule();control.apply();window.addEventListener('hashchange',()=>window.dispatchEvent(new PopStateEvent('popstate')));
window.qa.ready=true;
`;
const server=http.createServer((req,res)=>{
  const url=new URL(req.url,'http://localhost');
  if(url.pathname==='/archive/config.js'){res.setHeader('Content-Type','text/javascript');return res.end('/* ISOLATED TEST ONLY */');}
  if(url.pathname==='/archive/drive.mjs'){
    res.setHeader('Content-Type','text/javascript');return res.end(`import {defaults} from './preferences.mjs';
      export const secure=true,ready=true;
      export const prepareSignIn=async()=>{},signIn=async()=>{},clearSession=()=>{},release=()=>{};
      export const readPreferences=async()=>({value:JSON.parse(localStorage.getItem('argus-isolated-ui-test')).value});
      export const readArchive=async()=>({updated_at:'2026-11-05T10:00:00Z',packages:[],items:Array.from({length:80},(_,i)=>({id:'archive-test-'+i,platform:'rss',tool:'rss',sample:false,text:'SYNTHETIC ARCHIVE TEST',url:'https://example.invalid',published_at:'2026-11-05T23:30:00Z',files:[{name:'test.png',size:1,sha256:'a'.repeat(64)},{name:'test.mp4',size:1,sha256:'b'.repeat(64)}]}))});
      export const readMonitor=async()=>null;export const clearMedia=()=>{};
      export const attachment=async()=>{throw new Error('TEST: download unavailable');};`);
  }
  if(url.pathname==='/') {res.setHeader('Content-Type','text/html; charset=utf-8');return res.end(`<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ARGUS isolated UI test</title><link rel="stylesheet" href="/styles.css"><link rel="stylesheet" href="/workspace.css"><link rel="stylesheet" href="/control-center.css"><script src="/app.js"></script><script type="module" src="/fixture.mjs"></script><header id="cloud-toolbar">ISOLATED UI TEST · SYNTHETIC DATA <span id="cloud-status"></span><button id="cloud-alerts" hidden></button></header><div id="app-root"></div>`);}
  if(url.pathname==='/fixture.mjs'){res.setHeader('Content-Type','text/javascript');return res.end(fixture);}
  const relative=decodeURIComponent(url.pathname).replace(/^\/archive\//,'/').slice(1)||'index.html',folder=(/^(app\.(js|wasm)|styles.css)$/.test(relative)||relative.startsWith('icons/'))?'frontend/web':'frontend/cloud',file=path.resolve(root,folder,relative);
  if(!file.startsWith(path.join(root,folder)+path.sep)||!fs.existsSync(file)){res.statusCode=404;return res.end();}
  res.setHeader('Content-Type',file.endsWith('.mjs')||file.endsWith('.js')?'text/javascript':file.endsWith('.wasm')?'application/wasm':file.endsWith('.css')?'text/css':file.endsWith('.html')?'text/html; charset=utf-8':file.endsWith('.svg')?'image/svg+xml':'application/octet-stream');fs.createReadStream(file).pipe(res);
});
server.listen(process.env.ARGUS_QA_PORT||8768,'127.0.0.1',async()=>{
 if(process.argv.includes('--serve')){console.log('ISOLATED TEST http://127.0.0.1:8768/');return;}
 const {chromium}=require('playwright');let browser;
 try {
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
  const context=await browser.newContext({viewport:{width:1440,height:1000}}),page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error'&&!m.location().url?.endsWith('/favicon.ico'))errors.push(m.text());});
  page.on('dialog',d=>d.accept());const base='http://127.0.0.1:'+(process.env.ARGUS_QA_PORT||8768)+'/';await page.goto(base+'#/personalization');await page.waitForFunction(()=>window.qa?.ready);
  await page.getByLabel('Тема',{exact:true}).selectOption('dark');await page.getByLabel('Публікацій на сторінці').selectOption('50');await page.getByLabel('Розмір шрифту').selectOption('18');await page.getByLabel('Щільність стрічки').selectOption('compact');await page.getByLabel('Часова зона IANA').fill('UTC');
  await page.getByRole('button',{name:'Зберегти',exact:true}).click();await page.getByText('Збережено й перевірено у вашому приватному Drive.').waitFor();assert(await page.locator('html').evaluate(e=>e.classList.contains('dark')));
  await page.reload();await page.waitForFunction(()=>window.qa?.ready);assert.equal(await page.getByLabel('Тема',{exact:true}).inputValue(),'dark');assert.equal(await page.getByLabel('Публікацій на сторінці').inputValue(),'50');
  await page.getByLabel('Акцентний колір').fill('#7c3aed');await page.getByLabel('Зображення',{exact:true}).uncheck();await page.getByLabel('Відео',{exact:true}).uncheck();await page.getByLabel('Текстові прев’ю',{exact:true}).uncheck();await page.getByRole('button',{name:'Зберегти',exact:true}).click();assert.equal(await page.locator('html').evaluate(e=>e.style.getPropertyValue('--blue-600')),'#7c3aed');
  await page.goto(base+'archive/');await page.locator('#signin').click();await page.locator('.card').first().waitFor();assert.equal(await page.locator('.card').count(),50);assert.equal(await page.getByRole('button',{name:'Переглянути',exact:true}).count(),0);assert.equal(await page.locator('.card .text:visible').count(),0);await page.getByRole('button',{name:'Читати повністю',exact:true}).first().click();assert.equal(await page.locator('.card .text:visible').count(),1);await page.locator('#next').click();assert.equal(await page.locator('.card').count(),30);
  await page.goto(base+'#/personalization');await page.waitForFunction(()=>window.qa?.ready);await page.getByLabel('Зображення',{exact:true}).check();await page.getByLabel('Відео',{exact:true}).check();await page.getByLabel('Текстові прев’ю',{exact:true}).check();await page.getByRole('button',{name:'Зберегти',exact:true}).click();
  await page.evaluate(()=>window.scrollTo(0,0));await page.screenshot({path:path.join(evidence,'personalization.png'),fullPage:true});await page.screenshot({path:path.join(evidence,'review.png')});
  await page.goto(base+'#/');await page.waitForFunction(()=>window.qa?.ready);await page.locator('.post-card').first().waitFor();assert.equal(await page.locator('.post-card').count(),50);assert.equal(await page.locator('.post-card__text').first().evaluate(e=>getComputedStyle(e).fontSize),'18px');
  await page.goto(base+'#/comments');await page.waitForFunction(()=>window.qa?.ready);await page.getByText('SYNTHETIC comments route mounted',{exact:true}).waitFor();
  // Every user menu item must reach the same routed module as direct navigation.
  for(const [name,route] of [['Персоналізація','personalization'],['Профіль','profile'],['Налаштування','settings'],['Довідка','help']]){
   await page.locator('.sidebar__user-button').click();await page.locator('.sidebar__user-panel').getByRole('button',{name,exact:true}).click();assert(page.url().endsWith('#/'+route));await page.getByRole('heading',{name,exact:true}).waitFor();
  }
  await page.getByRole('searchbox').fill('401');assert.equal(await page.locator('.control-center details').count(),1);await page.getByText('Діагностика типових проблем',{exact:true}).click();await page.getByText(/401: увійдіть повторно/).waitFor();
  await page.goto(base+'#/profile');await page.waitForFunction(()=>window.qa?.ready);await page.getByLabel('Ім’я в ARGUS').fill('QA name');await page.getByRole('button',{name:'Зберегти',exact:true}).click();await page.reload();await page.waitForFunction(()=>window.qa?.ready);assert.equal(await page.getByLabel('Ім’я в ARGUS').inputValue(),'QA name');assert.equal(await page.locator('.sidebar__user-name').textContent(),'QA name');
  const avatar=page.getByLabel('Аватар: PNG, JPEG або WebP до 8 КБ');
  await avatar.setInputFiles({name:'avatar.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jB1sAAAAASUVORK5CYII=','base64')});await page.waitForFunction(()=>document.querySelector('.control-avatar').src.startsWith('data:image/png'));
  await page.getByRole('button',{name:'Зберегти',exact:true}).click();await page.reload();await page.waitForFunction(()=>window.qa?.ready);assert((await page.locator('.sidebar__avatar img').getAttribute('src')).startsWith('data:image/png'));
  await avatar.setInputFiles({name:'too-large.png',mimeType:'image/png',buffer:Buffer.alloc(8001)});await page.getByText('Завеликий або непідтримуваний файл.').waitFor();assert.equal(await avatar.inputValue(),'');
  await page.getByRole('button',{name:'Прибрати власний аватар',exact:true}).click();await page.getByRole('button',{name:'Зберегти',exact:true}).click();await page.reload();await page.waitForFunction(()=>window.qa?.ready);assert.equal(await page.locator('.sidebar__avatar img').count(),0);assert.equal(await page.locator('.sidebar__avatar').textContent(),'QN');
  await page.evaluate(()=>qa.fail=true);await page.getByLabel('Ім’я в ARGUS').fill('MUST NOT SAVE');await page.getByRole('button',{name:'Зберегти',exact:true}).click();await page.getByRole('alert').filter({hasText:'TEST: network failure'}).waitFor();await page.reload();await page.waitForFunction(()=>window.qa?.ready);assert.equal(await page.getByLabel('Ім’я в ARGUS').inputValue(),'QA name');
  await page.goto(base+'#/notifications');await page.waitForFunction(()=>window.qa?.ready);await page.getByLabel('Нові публікації',{exact:true}).check();await page.getByLabel('Ключові слова через кому').fill('повінь');await page.getByRole('button',{name:'Зберегти',exact:true}).click();await page.evaluate(()=>ArgusCloud.control.observePosts([{id:'fresh',text:'ПОВІНЬ',source_id:'one'}]));await page.locator('#cloud-alerts').waitFor({state:'visible'});
  await page.getByRole('button',{name:'Перевірити звук',exact:true}).click();await page.getByText('Сигнал надіслано аудіопристрою.').waitFor();
  await page.goto(base+'#/settings');await page.waitForFunction(()=>window.qa?.ready);
  assert.equal(await page.locator('.sidebar__user-role').textContent(),'test@example.invalid');
  for(const name of ['Загальні','Профіль','Моніторинг','Колектори','AI','Сповіщення','Архів','Система'])assert.equal(await page.getByRole('button',{name,exact:true}).count(),1);
  await page.getByRole('button',{name:'Моніторинг',exact:true}).click();await page.getByLabel('Інтервал перевірки, секунд').fill('1200');await page.getByRole('button',{name:'Застосувати до колектора'}).click();await page.getByText(/Команда збережена/).waitFor();await page.getByText('applied: TEST RECEIPT ONLY').waitFor({timeout:15000});assert.equal(await page.evaluate(()=>qa.calls.find(c=>c.action==='update').patch.sources.one.interval),1200);
  await page.getByRole('button',{name:'AI',exact:true}).click();await page.getByRole('button',{name:'Перевірити API',exact:true}).click();await page.getByText('applied: TEST RECEIPT ONLY').last().waitFor({timeout:15000});
  await page.screenshot({path:path.join(evidence,'system.png'),fullPage:true});
  await page.goto(base+'#/personalization');await page.waitForFunction(()=>window.qa?.ready);await page.getByLabel('Мова',{exact:true}).selectOption('en');await page.getByRole('button',{name:'Зберегти',exact:true}).click();await page.getByRole('heading',{name:'Personalization',exact:true}).waitFor();
  await page.getByRole('button',{name:'Restore defaults'}).click();await page.getByLabel('Тема',{exact:true}).waitFor();assert.equal(await page.getByLabel('Тема',{exact:true}).inputValue(),'system');
  await page.emulateMedia({colorScheme:'dark'});await page.waitForFunction(()=>document.documentElement.classList.contains('dark'));await page.emulateMedia({colorScheme:'light'});await page.waitForFunction(()=>!document.documentElement.classList.contains('dark'));
  await page.getByRole('button',{name:'↑ ДСНС ресурси',exact:true}).click();await page.getByRole('button',{name:'Зберегти',exact:true}).click();await page.reload();await page.waitForFunction(()=>window.qa?.ready);const positions=await page.locator('.sidebar__nav a').evaluateAll(nodes=>Object.fromEntries(nodes.map(n=>[n.getAttribute('href'),n.getBoundingClientRect().top])));assert(positions['#/dsns']<positions['#/']);assert.equal(await page.locator('.control-order').first().locator('span').textContent(),'ДСНС ресурси');
  await page.setViewportSize({width:390,height:844});await page.screenshot({path:path.join(evidence,'mobile.png'),fullPage:true});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.keyboard.press('Tab');assert(await page.evaluate(()=>document.activeElement!==document.body));
  await page.evaluate(async()=>{ArgusCloud.control.clear();qa.role='reader';await ArgusCloud.control.load();ArgusCloud.control.mount(document.querySelector('main'),'settings');});await page.getByRole('button',{name:'Моніторинг',exact:true}).click();await page.getByText('Системне керування доступне лише власнику архіву.').waitFor();assert.equal(await page.getByRole('button',{name:'Застосувати до колектора'}).count(),0);
  await page.evaluate(()=>ArgusCloud.control.mount(document.querySelector('main'),'profile'));await page.getByRole('button',{name:'Вийти з ARGUS',exact:true}).click();await page.getByText('TEST: signed out',{exact:true}).waitFor();assert.equal(await page.locator('#app-root').textContent(),'');assert.equal(await page.evaluate(()=>ArgusCloud.control.preferences().name),'');
  assert.deepEqual(errors,[]);fs.writeFileSync(path.join(evidence,'ui-results.json'),JSON.stringify({mode:'isolated synthetic UI; no production OAuth or real provider calls',passed:28,errors,screenshots:['personalization.png','review.png','system.png','mobile.png']},null,2));console.log('PASS: 28 isolated UI scenarios; no page errors');
 }catch(e){console.error(e);const pages=browser?.contexts().flatMap(c=>c.pages())||[];for(const p of pages){console.error((await p.locator('body').innerText()).slice(0,5000));await p.screenshot({path:path.join(evidence,'failure.png'),fullPage:true});}process.exitCode=1;}finally{await browser?.close();server.close();}
});
