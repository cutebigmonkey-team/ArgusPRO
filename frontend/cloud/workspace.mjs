import * as drive from './drive.mjs';
import {createWorkspaceData} from './workspace-data.mjs';
import {createReportsController} from './reports.mjs';
import {createKeywords} from './keywords.mjs';
import {refreshInterval} from './refresh-settings.mjs';
import {createVisibility} from './client-visibility.mjs';
const reports = createReportsController(async()=>{
  try {
    const snapshot=await drive.readArchive();
    try {return {snapshot,analysis:await drive.readAnalysis(snapshot)};}
    catch(e) {
      if(e.status===401) throw e;
      return {snapshot,analysis:null,warning:'Оцінки TypeSafe не вдалося прочитати. Довідку сформовано за архівом.'};
    }
  } catch(e) {if(e.status===401) ArgusCloud.logout(e.message);throw e;}
});
const root = document.getElementById('app-root'), login = document.getElementById('cloud-login');
const button = document.getElementById('signin'), error = document.getElementById('login-error');
const status = document.getElementById('cloud-status'), toolbar = document.getElementById('cloud-toolbar');
if (location.hash === '#/archive') location.replace('./archive/');
let generation = 0, booted = false, refreshTimer, response = null, snapshotDate, analysisDate, busy = false;
let sources=[], sourceRevision=0, currentAnalysis=null;
const badge=document.getElementById('cloud-new');
let pendingCount=0, lastDetails=0, analysisPending=false;
const visibility=createVisibility({renderSupported:typeof IntersectionObserver==='function'});
const renderObserver=typeof IntersectionObserver==='function'?new IntersectionObserver(entries=>{
  for(const entry of entries) if(entry.isIntersecting && ArgusCloud.authenticated)
    visibility.rendered(entry.target.dataset.argusPostId);
}):null;
new MutationObserver(()=>{
  if(!renderObserver || !ArgusCloud.authenticated) return;
  renderObserver.disconnect();
  for(const card of root.querySelectorAll('[data-argus-post-id]')) renderObserver.observe(card);
}).observe(root,{childList:true,subtree:true});
const readingOlder=()=> (document.querySelector('.dashboard-shell__wrapper')?.scrollTop || window.scrollY)>80;
function redraw() {
  if(location.hash === '#/keywords' || reports.isMounted()) return;
  const feed=root.querySelector('[data-argus-on-argus-live-feed]');
  if(feed) feed.dispatchEvent(new Event('argus-live-feed'));
  else if(!document.querySelector('.modal-overlay')) window.dispatchEvent(new PopStateEvent('popstate'));
}
badge.onclick=()=>{pendingCount=0;badge.hidden=true;redraw();};
window.ArgusCloud = {
  authenticated:false,
  recentDiscovery:true,
  keywords:createKeywords(),
  async addSource(name,url,region,origin,submit,message,overlay) {
    if(!this.authenticated || submit.disabled) return;
    const current=generation;
    submit.disabled=true; message.style.display='block'; message.textContent='Збереження у Google Drive…';
    try {
      const row=await drive.submitSource(name,url,region,origin,sources);
      if(current!==generation) return;
      sourceRevision++; sources=[row,...sources];
      update(activeSnapshot,currentAnalysis,analysisWarning);
      overlay.remove();
      window.dispatchEvent(new PopStateEvent('popstate'));
      status.textContent='Джерело «'+row.name+'» збережено. Воно в черзі на автоматичний збір.';
    } catch(e) {
      message.textContent=e.status===403 || e.status===404 ? 'Запис недоступний. Використайте Google-акаунт із правом редактора папки ARGUS.' : e.message;
    } finally {submit.disabled=false;}
  },
  mountReports(main) {reports.mount(main);},
  response(path) {
    if(!response || !this.authenticated) return JSON.stringify({status:401,body:{error:'Увійдіть до Argus.'}});
    const result=response(path),data=JSON.parse(result);
    if(new URL(path,'https://argus.invalid').pathname==='/api/posts' && Array.isArray(data.body?.posts)) visibility.api(data.body.posts);
    return result;
  },
  visibilityMetrics() {return visibility.snapshot();},
  logout(message = '') {
    generation++; pendingCount=0; badge.hidden=true; lastDetails=0; clearInterval(refreshTimer); drive.clearSession(); reports.clear(); response = null;
    visibility.reset();renderObserver?.disconnect();
    this.keywords = createKeywords();
    activeSnapshot=undefined; analysisWarning=''; sources=[]; sourceRevision++; currentAnalysis=null;
    document.querySelectorAll('.modal-overlay').forEach(el=>el.remove());
    this.authenticated = false;
    document.body.classList.remove('cloud-authenticated', 'cloud-menu-open');
    if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
    root.replaceChildren(); root.hidden = true; toolbar.hidden = true; login.hidden = false;
    error.textContent = message; status.textContent = ''; document.title = 'Вхід · ARGUS';
    button.disabled = !drive.secure || !drive.ready;
  },
};
function update(snapshot,analysis,warning='') {
  currentAnalysis=analysis;
  response = createWorkspaceData(snapshot,analysis,sources); snapshotDate = snapshot.updated_at; analysisDate=analysis?.updated_at;
  reports.update(snapshot,analysis);
  status.textContent = 'Оновлено: ' + (snapshotDate ? new Date(snapshotDate).toLocaleString('uk-UA') : 'архів порожній') +
    (warning ? ' · '+warning : analysis ? ' · Оцінки TypeSafe доступні' : ' · Оцінки TypeSafe очікуються');
}
let analysisWarning='', activeSnapshot;
async function refreshAnalysis(snapshot,current) {
  let analysis=null, warning='';
  try { analysis=await drive.readAnalysis(snapshot); }
  catch(e) { if(e.status===401) throw e; warning='Аналітика тимчасово недоступна'; }
  if(current!==generation || snapshot!==activeSnapshot) return;
  if(analysis?.updated_at!==analysisDate || warning!==analysisWarning) {
    analysisWarning=warning;
    update(snapshot,analysis,warning);
    if(booted && !readingOlder()) redraw();
  }
}
async function refresh() {
  if (busy || !ArgusCloud.authenticated) return;
  busy = true; const current = generation;
  void ArgusCloud.keywords.refresh();
  try {
    const revision=sourceRevision;
    const details=Date.now()-lastDetails>=60000;
    const snapshot=await drive.readArchive();
    if (current !== generation) return;
    if(snapshot!==activeSnapshot) {
      const ids=new Set(activeSnapshot.items.map(p=>p.id));
      pendingCount+=snapshot.items.filter(p=>!p.sample && !ids.has(p.id)).length;
      badge.hidden=pendingCount===0; badge.textContent='Нові публікації · '+pendingCount;
      activeSnapshot=snapshot;
      update(snapshot,currentAnalysis,analysisWarning);
      if(!readingOlder()) redraw();
    }
    if(details && !analysisPending) {
      lastDetails=Date.now(); analysisPending=true;
      void (async()=>{
        const latest=await drive.readSources();
        if(current!==generation) return;
        if(revision===sourceRevision && JSON.stringify(latest)!==JSON.stringify(sources)) {
          sources=latest; update(activeSnapshot,currentAnalysis,analysisWarning);
        }
        await refreshAnalysis(activeSnapshot,current);
      })().catch(e=>{if(current===generation) status.textContent=e.message;}).finally(()=>{analysisPending=false;});
    }
  } catch(e) {
    if (current === generation) {
      if ([401,403,404].includes(e.status)) ArgusCloud.logout(e.message);
      else status.textContent = e.message;
    }
  } finally {busy = false;}
}
button.onclick = async () => {
  button.disabled = true; error.textContent = ''; const current = generation;
  try {
    await drive.signIn();
    const [snapshot,rows] = await Promise.all([drive.readArchive(),drive.readSources()]);
    if (current !== generation) return;
    sources=rows; activeSnapshot=snapshot; analysisWarning='';
    update(snapshot,null); ArgusCloud.authenticated = true;
    void ArgusCloud.keywords.refresh();
    document.body.classList.add('cloud-authenticated');
    login.hidden = true; root.hidden = false; toolbar.hidden = false; document.title = 'ARGUS';
    if (!location.hash || location.hash === '#/login') history.replaceState(null, '', '#/');
    if (!booted) { await window.ArgusModule(); booted = true; }
    else window.dispatchEvent(new PopStateEvent('popstate'));
    if (current !== generation) {root.replaceChildren(); return;}
    refreshTimer = setInterval(() => {if (!document.hidden) refresh();}, refreshInterval(window.ARGUS_CLOUD_CONFIG));
    await refreshAnalysis(snapshot,current);
  } catch(e) {if (current === generation) ArgusCloud.logout(e.message);}
  finally {button.disabled = !drive.secure || !drive.ready;}
};
document.getElementById('cloud-logout').onclick = () => ArgusCloud.logout();
document.getElementById('cloud-refresh').onclick = refresh;
document.getElementById('cloud-feed-order').onchange = event => {
  ArgusCloud.recentDiscovery=event.target.value==='discovery';
  if(booted) redraw();
};
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
const menu = document.getElementById('cloud-menu');
menu.onclick = () => menu.setAttribute('aria-expanded', String(document.body.classList.toggle('cloud-menu-open')));
document.addEventListener('click', event => {
  if (event.target.closest('.sidebar a')) {
    document.body.classList.remove('cloud-menu-open'); menu.setAttribute('aria-expanded', 'false');
  }
});
window.addEventListener('hashchange', () => {
  if (location.hash === '#/archive' && ArgusCloud.authenticated) location.assign('./archive/');
  else if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
});
window.addEventListener('pagehide', () => ArgusCloud.logout());
drive.prepareSignIn().then(() => {button.disabled = false;}).catch(e => {error.textContent = e.message;});
