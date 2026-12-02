import * as drive from './drive.mjs';
import {createControlCenter} from './control-center.mjs';
import {assessment} from './analysis.mjs';
import {createWorkspaceData} from './workspace-data.mjs';
import {createKeywords} from './keywords.mjs';
import {loadArchiveCache, purgeArchiveCache} from './archive-cache.mjs';
import {ensureSectionStyles, installShell, purgeShellCache} from './shell.mjs';

const control=createControlCenter(drive,{onChange:()=>{if(activeSnapshot)update(activeSnapshot,currentAnalysis,analysisWarning);},getSnapshot:()=>activeSnapshot,logout:()=>ArgusCloud.logout()});
let commentsApi=null, reportsApi=null;
async function comments() {
  if(!commentsApi) {
    const {createComments}=await import('./comments.mjs');
    commentsApi=createComments(drive);
  }
  return commentsApi;
}
async function reports() {
  if(!reportsApi) {
    const {createReportsController}=await import('./reports.mjs');
    reportsApi=createReportsController(async()=>{
  try {
    const snapshot=await drive.readArchive();
    try {return {snapshot,analysis:await drive.readAnalysis(snapshot)};}
    catch(e) {
      if(e.status===401) throw e;
      return {snapshot,analysis:null,warning:'Оцінки TypeSafe не вдалося прочитати. Довідку сформовано за архівом.'};
    }
  } catch(e) {if(e.status===401) ArgusCloud.logout(e.message);throw e;}
    });
    if(activeSnapshot) reportsApi.update(activeSnapshot, currentAnalysis);
  }
  return reportsApi;
}

let ragChat=null;
let television=null;
async function ensureRagChat() {
  if(ragChat) return ragChat;
  const {createRagChat}=await import('./rag-chat.mjs');
  ragChat=createRagChat((path,options)=>drive.aiRequest(path,options));
  if(activeSnapshot) ragChat.update(activeSnapshot);
  return ragChat;
}
async function ensureTelevision() {
  if(television) return television;
  const {createTelevision}=await import('./television.mjs');
  television=createTelevision(drive);
  return television;
}

const root = document.getElementById('app-root'), login = document.getElementById('cloud-login');
const button = document.getElementById('signin'), error = document.getElementById('login-error');
const passwordButton = document.getElementById('signin-password');
const googlePanel = document.getElementById('login-google');
const passwordPanel = document.getElementById('login-password');
const changePanel = document.getElementById('login-change-password');
const passwordError = document.getElementById('password-login-error');
const changeError = document.getElementById('change-password-error');
const status = document.getElementById('cloud-status'), toolbar = document.getElementById('cloud-toolbar');
function showLoginPanel(mode='google') {
  googlePanel.hidden = mode !== 'google';
  passwordPanel.hidden = mode !== 'password';
  changePanel.hidden = mode !== 'change';
  if (mode === 'password') {
    passwordError.textContent = '';
    const user = document.getElementById('login-username');
    const pass = document.getElementById('login-password-input');
    // Clear immediately and again after paint — browsers may autofill after show.
    user.value = '';
    pass.value = '';
    user.setAttribute('autocomplete', 'off');
    pass.setAttribute('autocomplete', 'off');
    requestAnimationFrame(() => { user.value = ''; pass.value = ''; });
    setTimeout(() => { user.value = ''; pass.value = ''; }, 50);
  }
  if (mode === 'change') {
    changeError.textContent = '';
    document.getElementById('change-current').value = '';
    document.getElementById('change-new').value = '';
  }
}
if (location.hash === '#/archive') location.replace('./archive/');
let generation = 0, booted = false, refreshTimer, response = null, snapshotDate, analysisDate, busy = false;
let sources=[], sourceRevision=0, currentAnalysis=null;
let publishedAnalytics=null;
let pendingCritical=new Map();
let hydrating=false;
const badge=document.getElementById('cloud-new');
let pendingCount=0, lastDetails=0, analysisPending=false;
const readingOlder=()=> (document.querySelector('.dashboard-shell__wrapper')?.scrollTop || window.scrollY)>80;
function canUseGoogle(){return drive.secure && drive.ready;}
function canUsePassword(){return drive.secure && drive.passwordAuthReady;}
function syncLoginButtons() {
  button.disabled = !canUseGoogle();
  passwordButton.hidden = !drive.passwordAuthReady;
  passwordButton.disabled = !canUsePassword();
}
function redraw() {
  if(location.hash==='#/argus-ai') return;
  if(location.hash==='#/tv') return;
  if(['#/settings','#/personalization','#/profile','#/help','#/notifications'].includes(location.hash))return;
  if(location.hash==='#/comments') {void comments().then(c=>c.refresh()).catch(e=>{status.textContent=e.message;});return;}
  if(location.hash === '#/keywords' || reportsApi?.isMounted()) return;
  const analytics=root.querySelector('[data-argus-on-argus-live-analytics]');
  if(analytics) {analytics.dispatchEvent(new Event('argus-live-analytics'));return;}
  const feed=root.querySelector('[data-argus-on-argus-live-feed]');
  if(feed) feed.dispatchEvent(new Event('argus-live-feed'));
  else if(!document.querySelector('.modal-overlay')) window.dispatchEvent(new PopStateEvent('popstate'));
}
badge.onclick=()=>{pendingCount=0;badge.hidden=true;redraw();};
window.ArgusCloud = {
  control,
  authenticated:false,
  async mountAi(main) {
    if(!mountAi.loading) {
      mountAi.loading=import('./argus-ai.mjs').then(()=>{mountAi.replaced=window.ArgusCloud.mountAi;}).catch(error=>{mountAi.loading=null;throw error;});
    }
    try { await mountAi.loading; }
    catch { return (await ensureRagChat()).mount(main); }
    if(mountAi.replaced && mountAi.replaced!==mountAi) return mountAi.replaced(main);
    return (await ensureRagChat()).mount(main);
  },
  unmountAi() {ragChat?.unmount();},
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
  mountReports(main) {void reports().then(controller=>{if(main?.isConnected!==false) controller.mount(main);});},
  mountComments(main) {
    if(main && !main.childElementCount) {
      const note=document.createElement('p');
      note.className='boot-skeleton';
      note.textContent='Завантаження коментарів…';
      main.append(note);
    }
    void comments().then(controller=>{if(main?.isConnected!==false) controller.mount(main);});
  },
  async mountTelevision(main) {(await ensureTelevision()).mount(main);},
  unmountTelevision() {television?.clear();},
  response(path) {return response && this.authenticated ? response(path) : JSON.stringify({status:401,body:{error:'Увійдіть до Argus.'}});},
  logout(message = '', options = {}) {
    ragChat?.clear();
    television?.clear();
    pendingCritical.clear();
    control.clear();
    commentsApi?.clear();
    reportsApi?.clear();
    generation++; pendingCount=0; badge.hidden=true; lastDetails=0; clearInterval(refreshTimer); drive.clearSession(); response = null;
    if(!options.keepArchiveCache) { void purgeArchiveCache(); purgeShellCache(); }
    hydrating=false;
    this.keywords = createKeywords();
    activeSnapshot=undefined; analysisWarning=''; sources=[]; sourceRevision++; currentAnalysis=null;
    publishedAnalytics=null;
    document.querySelectorAll('.modal-overlay').forEach(el=>el.remove());
    this.authenticated = false;
    document.body.classList.remove('cloud-authenticated', 'cloud-menu-open');
    if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
    root.replaceChildren(); root.hidden = true; toolbar.hidden = true; login.hidden = false;
    error.textContent = message; status.textContent = ''; document.title = 'Вхід · ARGUS';
    showLoginPanel('google');
    syncLoginButtons();
  },
};
async function enterWorkspace(snapshot, rows, current, {pendingArchive=false}={}) {
  sources=rows; activeSnapshot=snapshot; analysisWarning=pendingArchive?'Завантаження архіву…':'';
  update(snapshot,null,analysisWarning); ArgusCloud.authenticated = true;
  document.body.classList.add('cloud-authenticated');
  login.hidden = true; root.hidden = false; toolbar.hidden = false; document.title = 'ARGUS';
  if (!location.hash || location.hash === '#/login' || location.hash === '#/') {
    history.replaceState(null, '', '#'+(control.preferences().startPage || 'feed'));
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  }
  // Preferences/identity load must not block first paint of the shell.
  void control.load().then(()=>{
    if(current!==generation) return;
    update(activeSnapshot,currentAnalysis,analysisWarning);
    control.apply();
    if(booted) window.dispatchEvent(new PopStateEvent('popstate'));
  }).catch(e=>{if(current===generation) status.textContent=e.message;});
  if (!booted) {
    const runtimePromise=ensureRuntime();
    const persisted=await loadArchiveCache(drive.archiveScope()).catch(()=>null);
    if(current!==generation) return;
    if(persisted?.value?.items?.length) {
      activeSnapshot=persisted.value;
      update(activeSnapshot,null,'Показано збережений архів. Звіряю з Drive…');
    }
    await runtimePromise;
    if(current!==generation) return;
    if(!root.childElementCount) {
      const note=document.createElement('p');
      note.className='boot-skeleton';
      note.textContent='Відкриваю ARGUS…';
      root.append(note);
    }
    await window.ArgusModule();
    booted = true;
  }
  else window.dispatchEvent(new PopStateEvent('popstate'));
  control.apply();
  if (current !== generation) {root.replaceChildren(); return;}
  let lastRefresh=0;
  refreshTimer = setInterval(() => {if (!document.hidden&&Date.now()-lastRefresh>=control.preferences().refreshSeconds*1000){lastRefresh=Date.now();void refresh();}}, 1000);
  if(pendingArchive) void hydrateWorkspace(current);
  else void refreshAnalysis(snapshot,current);
}
async function hydrateWorkspace(current) {
  if(hydrating) return;
  hydrating=true;
  status.textContent='Сеанс підтверджено. Завантажую архів і джерела…';
  try {
    const [snapshot,rows]=await Promise.all([drive.readArchive(),drive.readSources()]);
    if(current!==generation) return;
    sources=rows; sourceRevision++; activeSnapshot=snapshot; publishedAnalytics=null;
    update(snapshot,null,'Оцінки звіряються з архівом');
    redraw();
    await refreshAnalysis(snapshot,current);
    void ArgusCloud.keywords.refresh();
  } catch(e) {
    if(current!==generation) return;
    if([401,403,404].includes(e.status)) ArgusCloud.logout(e.message);
    else status.textContent=e.message || 'Не вдалося завантажити архів. Інтерфейс відкрито — спробуйте «Оновити».';
  } finally {
    hydrating=false;
  }
}
function update(snapshot,analysis,warning='') {
  ragChat?.update(snapshot);
  currentAnalysis=analysis;
  response = createWorkspaceData(snapshot,analysis,sources,publishedAnalytics,control.preferences()); snapshotDate = snapshot.updated_at; analysisDate=analysis?.updated_at;
  reportsApi?.update(snapshot,analysis);
  status.textContent = warning || (
    'Оновлено: ' + (snapshotDate ? new Date(snapshotDate).toLocaleString('uk-UA') : 'архів порожній') +
    (analysis ? ' · Оцінки TypeSafe доступні' : ' · Оцінки TypeSafe очікуються')
  );
}
let analysisWarning='', activeSnapshot;
async function refreshAnalysis(snapshot,current) {
  let analysis=null, warning='',published=null;
  try { analysis=await drive.readAnalysis(snapshot); }
  catch(e) { if(e.status===401) throw e; warning='Аналітика тимчасово недоступна'; }
  try {published=await drive.readPublishedAnalytics(snapshot);}
  catch(e) {if(e.status===401)throw e;warning='Snapshot статистики тимчасово недоступний; показано перевірений архів';}
  if(current!==generation || snapshot!==activeSnapshot) return;
  for(const [id,post] of pendingCritical) {
    const a=assessment(analysis,id);
    if(a){if(a.critical?.value===true)control.observePosts([{...post,critical:true}]);pendingCritical.delete(id);}
  }
  if(analysis!==currentAnalysis || warning!==analysisWarning || published!==publishedAnalytics) {
    publishedAnalytics=published;
    analysisWarning=warning;
    update(snapshot,analysis,warning);
    if(booted && (location.hash==='#/analytics' || !readingOlder())) redraw();
  }
}
async function refresh() {
  if (busy || !ArgusCloud.authenticated || hydrating) return;
  busy = true; const current = generation;
  void ArgusCloud.keywords.refresh();
  if(location.hash==='#/comments') void comments().then(c=>c.refresh()).catch(e=>{status.textContent=e.message;});
  try {
    const revision=sourceRevision;
    const details=Date.now()-lastDetails>=60000;
    const snapshot=await drive.readArchive();
    if (current !== generation) return;
    if(snapshot!==activeSnapshot) {
      const ids=new Set((activeSnapshot?.items||[]).map(p=>p.id));
      const fresh=snapshot.items.filter(p=>!ids.has(p.id));
      if(control.preferences().notifications.priority==='critical') {
        for(const p of fresh)pendingCritical.set(p.id,p);
        while(pendingCritical.size>1000)pendingCritical.delete(pendingCritical.keys().next().value);
      } else control.observePosts(fresh);
      pendingCount+=snapshot.items.filter(p=>!p.sample && !ids.has(p.id)).length;
      badge.hidden=pendingCount===0; badge.textContent='Нові публікації · '+pendingCount;
      activeSnapshot=snapshot;
      publishedAnalytics=null;
      update(snapshot,null,'Оцінки звіряються з новими публікаціями');
      if(location.hash==='#/analytics' || !readingOlder()) redraw();
      lastDetails=0;
    }
    if((details || lastDetails===0) && !analysisPending) {
      lastDetails=Date.now(); analysisPending=true;
      void (async()=>{
        if(control.preferences().notifications.errors) {try{control.observeErrors(await drive.readMonitor());}catch{}}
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
async function openAuthenticatedSession(current) {
  status.textContent='Сеанс підтверджено. Відкриваю інтерфейс…';
  await enterWorkspace(drive.emptyArchive(), [], current, {pendingArchive:true});
}
button.onclick = async () => {
  button.disabled = true; error.textContent = ''; const current = generation;
  try {
    if(!window.google?.accounts?.oauth2) {
      error.textContent='Підключення Google Sign-In…';
      await drive.prepareSignIn();
      if(current!==generation) return;
      error.textContent='';
    }
    await drive.signIn();
    if (current !== generation) return;
    await openAuthenticatedSession(current);
  } catch(e) {if (current === generation) ArgusCloud.logout(e.message);}
  finally {syncLoginButtons();}
};
passwordButton.onclick = () => showLoginPanel('password');
document.getElementById('login-password-back').onclick = () => showLoginPanel('google');
document.getElementById('change-password-logout').onclick = () => ArgusCloud.logout();
passwordPanel.addEventListener('submit', async event => {
  event.preventDefault();
  const current = generation;
  const submit = passwordPanel.querySelector('button[type=submit]');
  submit.disabled = true; passwordError.textContent = '';
  try {
    const result = await drive.passwordSignIn(
      document.getElementById('login-username').value,
      document.getElementById('login-password-input').value,
    );
    if (current !== generation) return;
    document.getElementById('login-password-input').value = '';
    if (result.must_change_password || drive.requiresPasswordChange()) {
      showLoginPanel('change');
      return;
    }
    await openAuthenticatedSession(current);
  } catch(e) {
    if (current === generation) passwordError.textContent = e.message;
  } finally {submit.disabled = false;}
});
changePanel.addEventListener('submit', async event => {
  event.preventDefault();
  const current = generation;
  const submit = changePanel.querySelector('button[type=submit]');
  submit.disabled = true; changeError.textContent = '';
  try {
    await drive.changePassword(
      document.getElementById('change-current').value,
      document.getElementById('change-new').value,
    );
    document.getElementById('change-current').value = '';
    document.getElementById('change-new').value = '';
    if (current !== generation) return;
    await openAuthenticatedSession(current);
  } catch(e) {
    if (current === generation) changeError.textContent = e.message;
  } finally {submit.disabled = false;}
});
login.addEventListener('click', event => {
  const toggle = event.target.closest('[data-toggle]');
  if (!toggle) return;
  const input = document.getElementById(toggle.dataset.toggle);
  if (!input) return;
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  toggle.textContent = show ? 'Сховати' : 'Показати';
});
document.getElementById('cloud-alerts').onclick=()=>{location.hash='#/notifications';document.getElementById('cloud-alerts').hidden=true;};
document.getElementById('cloud-logout').onclick = () => ArgusCloud.logout();
document.getElementById('cloud-refresh').onclick = refresh;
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
window.addEventListener('pagehide', () => ArgusCloud.logout('', {keepArchiveCache:true}));
let runtimePromise=null;
function ensureRuntime() {
  if(typeof window.ArgusModule==='function') return Promise.resolve();
  runtimePromise??=new Promise((resolve,reject)=>{
    const script=document.createElement('script');
    script.src=new URL('./app.js', import.meta.url).href;
    script.onload=()=>resolve();
    script.onerror=()=>{runtimePromise=null;reject(new Error('Не вдалося завантажити інтерфейс. Перевірте мережу і оновіть сторінку.'));};
    document.head.append(script);
  });
  return runtimePromise;
}
installShell();
ensureSectionStyles(location.hash);
syncLoginButtons();
void drive.probePasswordAuth().then(ok=>{
  syncLoginButtons();
  if(!ok && (window.ARGUS_CLOUD_CONFIG||{}).authBaseUrl && !error.textContent) {
    error.textContent='Логін/пароль тимчасово недоступний (сервер auth). Google Sign-In працює.';
  }
}).catch(()=>{syncLoginButtons();});
drive.prepareSignIn().then(() => {syncLoginButtons();}).catch(e => {
  if(canUsePassword()) error.textContent = e.message + ' Можна увійти за логіном.';
  else error.textContent = e.message;
  syncLoginButtons();
});
