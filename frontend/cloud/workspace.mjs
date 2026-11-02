import * as drive from './drive.mjs';
import {createWorkspaceData} from './workspace-data.mjs';
import {createReportsController} from './reports.mjs';
const reports = createReportsController();
const root = document.getElementById('app-root'), login = document.getElementById('cloud-login');
const button = document.getElementById('signin'), error = document.getElementById('login-error');
const status = document.getElementById('cloud-status'), toolbar = document.getElementById('cloud-toolbar');
if (location.hash === '#/archive') location.replace('./archive/');
let generation = 0, booted = false, refreshTimer, response = null, snapshotDate, analysisDate, busy = false;
window.ArgusCloud = {
  authenticated:false,
  mountReports(main) {reports.mount(main);},
  response(path) {return response && this.authenticated ? response(path) : JSON.stringify({status:401,body:{error:'Увійдіть до Argus.'}});},
  logout(message = '') {
    generation++; clearInterval(refreshTimer); drive.clearSession(); reports.clear(); response = null;
    activeSnapshot=undefined; analysisWarning='';
    this.authenticated = false;
    document.body.classList.remove('cloud-authenticated', 'cloud-menu-open');
    if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
    root.replaceChildren(); root.hidden = true; toolbar.hidden = true; login.hidden = false;
    error.textContent = message; status.textContent = ''; document.title = 'Вхід · ARGUS';
    button.disabled = !drive.secure || !drive.ready;
  },
};
function update(snapshot,analysis,warning='') {
  response = createWorkspaceData(snapshot,analysis); snapshotDate = snapshot.updated_at; analysisDate=analysis?.updated_at;
  reports.update(snapshot,analysis);
  status.textContent = 'Оновлено: ' + (snapshotDate ? new Date(snapshotDate).toLocaleString('uk-UA') : 'архів порожній') +
    (warning ? ' · '+warning : analysis ? ' · Оцінки TypeSafe доступні' : ' · Оцінки TypeSafe очікуються');
}
let analysisWarning='', activeSnapshot;
async function refreshAnalysis(snapshot,current) {
  let analysis=null, warning='';
  try { analysis=await drive.readAnalysis(); }
  catch(e) { if(e.status===401) throw e; warning='Аналітика тимчасово недоступна'; }
  if(current!==generation || snapshot!==activeSnapshot) return;
  if(analysis?.updated_at!==analysisDate || warning!==analysisWarning) {
    analysisWarning=warning;
    update(snapshot,analysis,warning);
    if(booted) window.dispatchEvent(new PopStateEvent('popstate'));
  }
}
async function refresh() {
  if (busy || !ArgusCloud.authenticated) return;
  busy = true; const current = generation;
  try {
    const snapshot = await drive.readArchive();
    if (current !== generation) return;
    if(snapshot!==activeSnapshot) {
      activeSnapshot=snapshot; analysisWarning='';
      update(snapshot,null);
      window.dispatchEvent(new PopStateEvent('popstate'));
    }
    await refreshAnalysis(snapshot,current);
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
    const snapshot = await drive.readArchive();
    if (current !== generation) return;
    activeSnapshot=snapshot; analysisWarning='';
    update(snapshot,null); ArgusCloud.authenticated = true;
    document.body.classList.add('cloud-authenticated');
    login.hidden = true; root.hidden = false; toolbar.hidden = false; document.title = 'ARGUS';
    if (!location.hash || location.hash === '#/login') history.replaceState(null, '', '#/');
    if (!booted) { await window.ArgusModule(); booted = true; }
    else window.dispatchEvent(new PopStateEvent('popstate'));
    if (current !== generation) {root.replaceChildren(); return;}
    refreshTimer = setInterval(() => {if (!document.hidden) refresh();}, 30000);
    await refreshAnalysis(snapshot,current);
  } catch(e) {if (current === generation) ArgusCloud.logout(e.message);}
  finally {button.disabled = !drive.secure || !drive.ready;}
};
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
window.addEventListener('pagehide', () => ArgusCloud.logout());
drive.prepareSignIn().then(() => {button.disabled = false;}).catch(e => {error.textContent = e.message;});
