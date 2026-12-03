import * as drive from './drive.mjs';
import {readArchiveCache, clearArchiveCache, bindArchiveScope} from './archive-cache.mjs';
import {ensureApp, ensureStyles} from './shell-load.mjs';
import {startRuntimePerf} from './runtime-perf.mjs';
import {createControlCenter} from './control-center.mjs';
import {assessment} from './analysis.mjs';
import {createWorkspaceData} from './workspace-data.mjs';
import {createReportsController} from './reports.mjs';
import {createKeywords} from './keywords.mjs';
import {createComments} from './comments.mjs';

const control=createControlCenter(drive,{onChange:()=>{if(activeSnapshot)update(activeSnapshot,currentAnalysis,analysisWarning);},getSnapshot:()=>activeSnapshot,logout:()=>ArgusCloud.logout()});
const mountControl=control.mount.bind(control);
control.mount=(main,section)=>{void ensureStyles('./control-center.css');return mountControl(main,section);};
const comments=createComments(drive);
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

let ragChat=null;
let television=null;
let maps=null;
async function ensureRagChat() {
  if(ragChat) return ragChat;
  await ensureStyles('./rag-chat.css');
  const {createRagChat}=await import('./rag-chat.mjs');
  ragChat=createRagChat((path,options)=>drive.aiRequest(path,options));
  if(activeSnapshot) ragChat.update(activeSnapshot);
  return ragChat;
}
async function ensureTelevision() {
  if(television) return television;
  await ensureStyles('./television.css');
  const {createTelevision}=await import('./television.mjs');
  television=createTelevision(drive);
  return television;
}
async function ensureMaps() {
  if(maps) return maps;
  await ensureStyles('./maps.css');
  const {createMaps}=await import('./maps.mjs');
  maps=createMaps(drive,{response:(path)=>globalThis.ArgusCloud.response(path)});
  return maps;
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
  const changing = mode === 'change';
  googlePanel.hidden = changing;
  passwordPanel.hidden = changing || !drive.passwordAuthReady;
  changePanel.hidden = !changing;
  const divider = document.getElementById('login-or');
  const brand = document.getElementById('login-card-brand');
  const title = document.getElementById('login-card-title');
  if (divider) divider.hidden = passwordPanel.hidden;
  if (brand) brand.hidden = changing;
  if (title) title.hidden = changing;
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
const loginWait = document.getElementById('login-wait');
const loginWaitFill = document.getElementById('login-wait-fill');
const loginWaitText = document.getElementById('login-wait-text');
const loginWaitTrack = loginWait.querySelector('[role=progressbar]');
let loginWaitTimer = 0, loginWaitKind = '';
function startLoginWait(kind, label, budgetMs = 0) {
  loginWaitKind = kind;
  const host = kind === 'password'
    ? (!changePanel.hidden ? changePanel : passwordPanel)
    : (kind === 'open' && document.activeElement?.closest('#login-password') ? passwordPanel
      : !googlePanel.hidden ? googlePanel
      : !passwordPanel.hidden ? passwordPanel
      : changePanel);
  host.append(loginWait);
  loginWait.hidden = false;
  loginWait.classList.toggle('login-wait--timed', budgetMs > 0);
  const started = Date.now();
  let shown = '';
  const tick = () => {
    let next = label;
    if (budgetMs > 0) {
      const left = Math.max(0, Math.ceil((budgetMs - (Date.now() - started)) / 1000));
      const ratio = Math.min(1, (Date.now() - started) / budgetMs);
      loginWaitFill.style.width = `${Math.round(ratio * 100)}%`;
      loginWaitTrack.setAttribute('aria-valuenow', String(Math.round(ratio * 100)));
      next = left > 0 ? `${label} · ще до ${left} с` : `${label} · завершую…`;
    } else {
      loginWaitFill.style.width = '';
      loginWaitTrack.removeAttribute('aria-valuenow');
    }
    if (next !== shown) { shown = next; loginWaitText.textContent = next; }
  };
  tick();
  clearInterval(loginWaitTimer);
  loginWaitTimer = setInterval(tick, 250);
}
function stopLoginWait(kind) {
  if (kind && loginWaitKind !== kind) return;
  clearInterval(loginWaitTimer);
  loginWaitTimer = 0;
  loginWaitKind = '';
  loginWait.hidden = true;
  loginWait.classList.remove('login-wait--timed');
  loginWaitFill.style.width = '0';
}
let archiveCountdown = 0;
function startArchiveCountdown() {
  const started = Date.now();
  clearInterval(archiveCountdown);
  const tick = () => {
    if (archivePhase !== 'loading') return;
    const left = Math.max(0, Math.ceil((drive.DRIVE_TIMEOUT_MS - (Date.now() - started)) / 1000));
    status.textContent = left > 0 ? `Завантаження архіву · ще до ${left} с` : 'Завантаження архіву · завершую…';
  };
  tick();
  archiveCountdown = setInterval(tick, 250);
}
function stopArchiveCountdown() {
  clearInterval(archiveCountdown);
  archiveCountdown = 0;
}
function syncLoginButtons() {
  button.disabled = !canUseGoogle();
  passwordButton.hidden = true;
  passwordButton.disabled = !canUsePassword();
  if (changePanel.hidden) {
    passwordPanel.hidden = !drive.passwordAuthReady;
    const divider = document.getElementById('login-or');
    if (divider) divider.hidden = passwordPanel.hidden;
  }
  if (!button.disabled && loginWaitKind === 'boot') stopLoginWait('boot');
}
function redraw() {
  if(location.hash==='#/argus-ai') return;
  if(location.hash==='#/tv') return;
  if(location.hash==='#/maps') return;
  if(['#/settings','#/personalization','#/profile','#/help','#/notifications'].includes(location.hash))return;
  if(location.hash==='#/comments') {void comments.refresh().catch(e=>{status.textContent=e.message;});return;}
  if(location.hash === '#/keywords' || reports.isMounted()) return;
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
  async mountAi(main) {(await ensureRagChat()).mount(main);},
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
  mountReports(main) {reports.mount(main);},
  mountComments(main) {void comments.mount(main);},
  async mountTelevision(main) {(await ensureTelevision()).mount(main);},
  unmountTelevision() {television?.clear();},
  async mountMaps(main) {(await ensureMaps()).mount(main);},
  unmountMaps() {maps?.clear();},
  response(path) {return response && this.authenticated ? response(path) : JSON.stringify({status:401,body:{error:'Увійдіть до Argus.'}});},
  archiveSnapshot() {return {snapshot:activeSnapshot, phase:archivePhase, error:archiveError};},
  logout(message = '', options = {}) {
    if (!options.retainArchive) { bindArchiveScope(''); void clearArchiveCache(); }
    ragChat?.clear();
    television?.clear();
    maps?.clear();
    pendingCritical.clear();
    control.clear();
    comments.clear();
    generation++; pendingCount=0; badge.hidden=true; lastDetails=0; clearInterval(refreshTimer); drive.clearSession(); reports.clear(); response = null;
    hydrating=false;
    this.keywords = createKeywords();
    activeSnapshot=undefined; analysisWarning=''; archivePhase='ready'; archiveError=''; sources=[]; sourceRevision++; currentAnalysis=null;
    publishedAnalytics=null;
    document.querySelectorAll('.modal-overlay').forEach(el=>el.remove());
    this.authenticated = false;
    document.body.classList.remove('cloud-authenticated', 'cloud-menu-open', 'argus-filters-open', 'argus-has-filters');
    if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
    root.replaceChildren(); root.hidden = true; toolbar.hidden = true; login.hidden = false;
    stopArchiveCountdown();
    error.textContent = message; status.textContent = ''; document.title = 'Вхід · ARGUS';
    showLoginPanel('google');
    syncLoginButtons();
  },
};
let mapsHeal = false, mapsHealAttempts = 0;
function healMapsStub() {
  if (mapsHeal || mapsHealAttempts > 2 || location.hash !== '#/maps' || !ArgusCloud.authenticated) return;
  const main = document.querySelector('.dashboard-shell__main');
  if (!main?.querySelector('.placeholder-card') || main.querySelector('.argus-maps')) return;
  mapsHeal = true;
  mapsHealAttempts++;
  Promise.resolve(ArgusCloud.mountMaps(main)).finally(() => { mapsHeal = false; });
}
const mapsRoot = document.getElementById('app-root');
if (mapsRoot) new MutationObserver(() => healMapsStub()).observe(mapsRoot, {childList: true, subtree: true});
async function enterWorkspace(snapshot, rows, current, {pendingArchive=false}={}) {
  let opening = snapshot;
  let cachedOpen = false;
  if (pendingArchive) {
    const cached = await Promise.race([
      readArchiveCache(),
      new Promise(resolve => setTimeout(() => resolve(null), 180)),
    ]);
    if (current !== generation) return;
    if (cached && Array.isArray(cached.items) && cached.items.length) {
      opening = cached;
      cachedOpen = true;
    }
  }
  sources=rows; activeSnapshot=opening; analysisWarning='';
  archivePhase=pendingArchive?'loading':'ready'; archiveError='';
  update(opening,null,pendingArchive?(cachedOpen?'Показано збережений архів. Звіряю зі сховищем…':'Завантаження архіву…'):''); ArgusCloud.authenticated = true;
  document.body.classList.add('cloud-authenticated');
  login.hidden = true; root.hidden = false; toolbar.hidden = false; document.title = 'ARGUS';
  if (pendingArchive && !cachedOpen) startArchiveCountdown();
  if (!location.hash || location.hash === '#/login' || location.hash === '#/') {
    history.replaceState(null, '', '#'+(control.preferences().startPage || 'feed'));
  }
  // Preferences load refreshes bindings. It must not put the boot notice back.
  void control.load().then(()=>{
    if(current!==generation) return;
    const visible=status.textContent;
    update(activeSnapshot,currentAnalysis,analysisWarning);
    if(archivePhase==='loading'||archivePhase==='error') status.textContent=visible;
    control.apply();
    if(booted) window.dispatchEvent(new PopStateEvent('popstate'));
  }).catch(e=>{if(current===generation){archivePhase='error';archiveError=e.message;status.textContent=e.message;ArgusCloud.syncAiArchive?.(activeSnapshot);}});
  if (!booted) { await ensureApp(); await window.ArgusModule(); booted = true; }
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
  archivePhase=activeSnapshot?.items?.length ? 'ready' : 'loading'; archiveError='';
  if (!archiveCountdown && archivePhase==='loading') startArchiveCountdown();
  try {
    const [snapshot,rows]=await Promise.all([drive.readArchive(),drive.readSources()]);
    if(current!==generation) return;
    if(Array.isArray(snapshot?.items) && !snapshot.items.length && activeSnapshot?.items?.length) {
      archivePhase='ready'; archiveError='';
      stopArchiveCountdown();
      status.textContent='Сховище повернуло порожній зріз. Залишено перевірені публікації.';
      return;
    }
    sources=rows; sourceRevision++; activeSnapshot=snapshot; publishedAnalytics=null;
    archivePhase='ready'; archiveError='';
    stopArchiveCountdown();
    update(snapshot,null,'Оцінки звіряються з архівом');
    redraw();
    await refreshAnalysis(snapshot,current);
    void ArgusCloud.keywords.refresh();
  } catch(e) {
    if(current!==generation) return;
    if([401,403,404].includes(e.status)) ArgusCloud.logout(e.message);
    else {
      archivePhase='error';
      archiveError=e.message || 'Не вдалося завантажити архів. Інтерфейс відкрито — спробуйте «Оновити».';
      stopArchiveCountdown();
      status.textContent=archiveError;
      ArgusCloud.syncAiArchive?.(activeSnapshot);
    }
  } finally {
    hydrating=false;
    if (archivePhase !== 'loading') stopArchiveCountdown();
  }
}
function update(snapshot,analysis,warning='') {
  ragChat?.update(snapshot);
  currentAnalysis=analysis;
  response = createWorkspaceData(snapshot,analysis,sources,publishedAnalytics,control.preferences()); snapshotDate = snapshot.updated_at; analysisDate=analysis?.updated_at;
  reports.update(snapshot,analysis);
  ArgusCloud.syncAiArchive?.(snapshot);
  if (location.hash === '#/maps') maps?.refreshArchive?.();
  const tail = snapshot?.live_degraded ? ' · Живий хвіст архіву недоступний, показано перевірений зріз' : '';
  status.textContent = (warning || (
    'Оновлено: ' + (snapshotDate ? new Date(snapshotDate).toLocaleString('uk-UA') : 'архів порожній') +
    (analysis ? ' · Оцінки TypeSafe доступні' : ' · Оцінки TypeSafe очікуються')
  )) + tail;
}
let analysisWarning='', activeSnapshot, archivePhase='ready', archiveError='';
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
  if (!ArgusCloud.authenticated) {
    if (!toolbar.hidden) void openAuthenticatedSession(generation);
    return;
  }
  if (busy || hydrating) return;
  busy = true; const current = generation;
  void ArgusCloud.keywords.refresh();
  if(location.hash==='#/comments') void comments.refresh().catch(e=>{status.textContent=e.message;});
  try {
    const revision=sourceRevision;
    const details=Date.now()-lastDetails>=60000;
    const snapshot=await drive.readArchive();
    if (current !== generation) return;
    if(Array.isArray(snapshot?.items) && !snapshot.items.length && activeSnapshot?.items?.length) {
      status.textContent='Оновлення повернуло порожній зріз. Залишено перевірені публікації.';
      return;
    }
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
  document.body.classList.add('cloud-authenticated');
  login.hidden = true; root.hidden = false; toolbar.hidden = false; document.title = 'ARGUS';
  status.textContent='Сеанс підтверджено. Читаю перевірений архів…';
  let snapshot, rows;
  try {
    [snapshot, rows] = await Promise.all([drive.readVerifiedBase(), drive.readSources()]);
  } catch(e) {
    if(current!==generation || e?.message==='Сеанс завершено.') return;
    if([401,403,404].includes(e.status)) { ArgusCloud.logout(e.message); return; }
    archivePhase='error';
    archiveError=e.message || 'Не вдалося прочитати архів.';
    status.textContent=archiveError;
    return;
  }
  if(current!==generation) return;
  await enterWorkspace(snapshot, rows, current);
  void hydrateWorkspace(current);
}
button.onclick = async () => {
  button.disabled = true; error.textContent = ''; const current = generation;
  try {
    if(!window.google?.accounts?.oauth2) {
      startLoginWait('gsi', 'Підключення Google Sign-In', drive.GSI_TIMEOUT_MS);
      await drive.prepareSignIn();
      if(current!==generation) return;
    }
    startLoginWait('google', 'Вхід через Google · підтвердіть вікно');
    await drive.signIn();
    if (current !== generation) return;
    bindArchiveScope('google');
    startLoginWait('open', 'Відкриваю систему', drive.DRIVE_TIMEOUT_MS);
    await openAuthenticatedSession(current);
  } catch(e) {if (current === generation) ArgusCloud.logout(e.message);}
  finally {stopLoginWait(); syncLoginButtons();}
};
passwordButton.onclick = () => showLoginPanel('password');
document.getElementById('login-password-back').onclick = () => showLoginPanel('google');
document.getElementById('change-password-logout').onclick = () => ArgusCloud.logout();
passwordPanel.addEventListener('submit', async event => {
  event.preventDefault();
  const current = generation;
  const submit = passwordPanel.querySelector('button[type=submit]');
  submit.disabled = true; passwordError.textContent = '';
  startLoginWait('password', 'Вхід за логіном', drive.AUTH_TIMEOUT_MS);
  try {
    const username = document.getElementById('login-username').value;
    const result = await drive.passwordSignIn(
      username,
      document.getElementById('login-password-input').value,
    );
    if (current !== generation) return;
    bindArchiveScope('password:' + username.trim().toLocaleLowerCase('uk-UA'));
    document.getElementById('login-password-input').value = '';
    if (result.must_change_password || drive.requiresPasswordChange()) {
      showLoginPanel('change');
      return;
    }
    startLoginWait('open', 'Відкриваю систему', drive.DRIVE_TIMEOUT_MS);
    await openAuthenticatedSession(current);
  } catch(e) {
    if (current === generation) passwordError.textContent = e.message;
  } finally {stopLoginWait(); submit.disabled = false;}
});
changePanel.addEventListener('submit', async event => {
  event.preventDefault();
  const current = generation;
  const submit = changePanel.querySelector('button[type=submit]');
  submit.disabled = true; changeError.textContent = '';
  startLoginWait('password', 'Зміна пароля', drive.AUTH_TIMEOUT_MS);
  try {
    await drive.changePassword(
      document.getElementById('change-current').value,
      document.getElementById('change-new').value,
    );
    document.getElementById('change-current').value = '';
    document.getElementById('change-new').value = '';
    if (current !== generation) return;
    startLoginWait('open', 'Відкриваю систему', drive.DRIVE_TIMEOUT_MS);
    await openAuthenticatedSession(current);
  } catch(e) {
    if (current === generation) changeError.textContent = e.message;
  } finally {stopLoginWait(); submit.disabled = false;}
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
const refreshIcon = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg>';
const menuIcon = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg>';
function syncChrome() {
  if (!ArgusCloud.authenticated) return;
  const app = document.getElementById('app-root');
  if (!app) return;
  const en = control.preferences().language === 'en';
  const sidebar = app.querySelector('.sidebar');
  if (sidebar) {
    let dock = sidebar.querySelector('.argus-dock');
    if (!dock) {
      dock = document.createElement('div');
      dock.className = 'argus-dock';
      const row = document.createElement('div');
      row.className = 'argus-dock__row';
      const sync = document.createElement('p');
      sync.className = 'argus-dock__sync';
      sync.setAttribute('aria-live', 'polite');
      const refreshBtn = document.createElement('button');
      refreshBtn.type = 'button';
      refreshBtn.className = 'argus-dock__refresh';
      refreshBtn.innerHTML = refreshIcon;
      refreshBtn.onclick = () => document.getElementById('cloud-refresh').click();
      const alerts = document.createElement('button');
      alerts.type = 'button';
      alerts.className = 'argus-dock__alerts';
      alerts.onclick = () => document.getElementById('cloud-alerts').click();
      row.append(sync, refreshBtn);
      dock.append(row, alerts);
      const user = sidebar.querySelector('.sidebar__user');
      if (user) sidebar.insertBefore(dock, user);
      else sidebar.append(dock);
    }
    const refreshBtn = dock.querySelector('.argus-dock__refresh');
    const refreshLabel = en ? 'Refresh data' : 'Оновити дані';
    if (refreshBtn.getAttribute('aria-label') !== refreshLabel) {
      refreshBtn.setAttribute('aria-label', refreshLabel);
      refreshBtn.title = refreshLabel;
    }
    const sync = dock.querySelector('.argus-dock__sync');
    if (sync.textContent !== status.textContent) {
      sync.textContent = status.textContent;
      sync.title = status.textContent;
    }
    const alerts = dock.querySelector('.argus-dock__alerts');
    const alertSource = document.getElementById('cloud-alerts');
    if (alerts.hidden !== alertSource.hidden) alerts.hidden = alertSource.hidden;
    if (alerts.textContent !== alertSource.textContent) alerts.textContent = alertSource.textContent;
    if (alerts.title !== alertSource.textContent) alerts.title = alertSource.textContent;
  }
  let menuBtn = app.querySelector(':scope > .argus-menu-btn');
  if (!menuBtn) {
    menuBtn = document.createElement('button');
    menuBtn.type = 'button';
    menuBtn.className = 'argus-menu-btn';
    menuBtn.innerHTML = menuIcon;
    menuBtn.onclick = () => {
      menu.click();
      menuBtn.setAttribute('aria-expanded', menu.getAttribute('aria-expanded') || 'false');
    };
    app.append(menuBtn);
  }
  const menuLabel = en ? 'Section menu' : 'Меню розділів';
  if (menuBtn.getAttribute('aria-label') !== menuLabel) menuBtn.setAttribute('aria-label', menuLabel);
  const expanded = document.body.classList.contains('cloud-menu-open') ? 'true' : 'false';
  if (menuBtn.getAttribute('aria-expanded') !== expanded) menuBtn.setAttribute('aria-expanded', expanded);
  const onFeed = location.hash === '#/' || location.hash === '#/dsns';
  const header = onFeed ? app.querySelector('.page-header') : null;
  let chip = app.querySelector('.argus-new-chip');
  if (header && !badge.hidden) {
    if (!chip) {
      chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'argus-new-chip';
      chip.onclick = () => badge.click();
    }
    if (chip.textContent !== badge.textContent) chip.textContent = badge.textContent;
    if (chip.parentElement !== header) header.append(chip);
  } else if (chip) chip.remove();
  const postsLink = app.querySelector('.sidebar__nav a[href="#/"]');
  const count = postsLink?.querySelector('.argus-nav-count') || null;
  if (postsLink && !onFeed && !badge.hidden) {
    const mark = count || document.createElement('span');
    mark.className = 'argus-nav-count';
    const label = badge.textContent.replace(/^Нові публікації\s*·\s*/, '') || badge.textContent;
    if (mark.textContent !== label) mark.textContent = label;
    if (mark.title !== badge.textContent) mark.title = badge.textContent;
    if (mark.parentElement !== postsLink) postsLink.append(mark);
  } else if (count) count.remove();
  const localRefresh = app.querySelector('.topbar__refresh-btn');
  if (localRefresh && !localRefresh.dataset.argusArchiveRefresh) {
    localRefresh.dataset.argusArchiveRefresh = '1';
    localRefresh.setAttribute('aria-label', en ? 'Refresh' : 'Оновити');
    localRefresh.title = en ? 'Refresh archive' : 'Оновити архів';
    localRefresh.addEventListener('click', () => document.getElementById('cloud-refresh').click());
  }
}
let chromeScheduled = false;
function scheduleChrome() {
  if (chromeScheduled) return;
  chromeScheduled = true;
  requestAnimationFrame(() => {
    chromeScheduled = false;
    syncChrome();
  });
}
new MutationObserver(scheduleChrome).observe(document.getElementById('app-root'), {childList:true, subtree:true});
new MutationObserver(scheduleChrome).observe(document.getElementById('cloud-toolbar'), {subtree:true, childList:true, characterData:true, attributes:true, attributeFilter:['hidden']});
window.addEventListener('hashchange', () => {
  if (location.hash === '#/archive' && ArgusCloud.authenticated) location.assign('./archive/');
  else if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
});
window.addEventListener('pagehide', () => ArgusCloud.logout('', {retainArchive:true}));
startRuntimePerf();
startLoginWait('boot', 'Підключення входу', drive.GSI_TIMEOUT_MS);
syncLoginButtons();
void drive.probePasswordAuth().then(ok=>{
  syncLoginButtons();
  if(!ok && (window.ARGUS_CLOUD_CONFIG||{}).authBaseUrl && !error.textContent) {
    error.textContent='Логін/пароль тимчасово недоступний (сервер auth). Google Sign-In працює.';
  }
}).catch(()=>{syncLoginButtons();});
drive.prepareSignIn().then(() => {stopLoginWait('boot'); syncLoginButtons();}).catch(e => {
  stopLoginWait('boot');
  if(canUsePassword()) error.textContent = e.message + ' Можна увійти за логіном.';
  else error.textContent = e.message;
  syncLoginButtons();
});
