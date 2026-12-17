import {isYandexNewsroom} from './catalog.mjs';
import {mountAccountForm} from './account-form.mjs';
import * as drive from './drive.mjs';
import {clearArchiveCache, bindArchiveScope} from './archive-cache.mjs';
import {createFeedCache} from './feed-cache.mjs';

const feedCache=createFeedCache();
import {ensureApp, ensureStyles} from './shell-load.mjs';
import {startRuntimePerf} from './runtime-perf.mjs';
import {createControlCenter} from './control-center.mjs';
import {assessment,analysisForArchive,recoverArchiveScores,unchangedScores} from './analysis.mjs';
import {syncAnalyticsLoad,syncArchiveProgress} from './analytics-preview.mjs';
import {warmPostTone} from './post-tone.mjs';
import {createAnalyticsReader,syncViewNotice} from './analytics-reader.mjs';
import {createWorkspaceData} from './workspace-data.mjs';
import {createPushPostCard} from './push-post.mjs';
import {createPostReader} from './post-reader.mjs';
import {createReportsController, workspaceReportInputs} from './reports.mjs';
import {createKeywords} from './keywords.mjs';
import {createComments} from './comments.mjs';
import {createPlatformPreviewCache,createRecentFeedRetry,isOfficialSocialPost,mergeLiveFeedRows,officialSocialRows,startupPlatformRows} from './journal.mjs';

const control=createControlCenter(drive,{onChange:()=>{if(activeSnapshot)update(activeSnapshot,currentAnalysis,analysisWarning);},getSnapshot:()=>initialFeedPending||startupFeedBlocked?null:activeSnapshot,logout:()=>ArgusCloud.logout('',{revoke:true})});
const mountControl=control.mount.bind(control);
control.mount=(main,section)=>{void ensureStyles('./control-center.css');return mountControl(main,section);};
const comments=createComments(drive);
const reports = createReportsController(workspaceReportInputs(drive,error=>ArgusCloud.logout(error.message),async()=>{
  // The global prefix can omit quieter platforms. Offer already verified
  // projections to the partial report without requesting each lane again.
  const projections=[];
  if(startupHot?.feed)projections.push(startupHot.feed);
  if(startupJournalPlatforms)projections.push({head:startupJournalPlatforms.head,byPlatform:startupJournalPlatforms.rows});
  for(const platform of new Set([...platformResponses.keys(),startupSelectedPlatform])){
    const lane=platformPreview.peek(platform);
    if(lane?.head)projections.push(lane);
  }
  if(startupFeedItems?.length)return {items:startupFeedItems,head:startupFeedHead,projections};
  if(projections.length)return {items:[],projections};
  const envelope=await feedCache.read();
  if(!envelope)return null;
  try {return await drive.verifyRecentFeed(envelope);}
  catch {return null;}
},()=>analyticsReader.current()),()=>sources);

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
const postReader = createPostReader(root, {
  drive, control, retry:()=>void refresh(), onClose:scheduleChrome,
  demandHistory(platform) {
    // An All posts card can have a complete copy in its platform feed.
    // Reuse the existing throttled request while the archive catches up.
    if (initialFeedPending && onFeedRoute()) requestSelectedPlatform(generation,platform);
    demandHistory();
  },
  state:()=>({authenticated:ArgusCloud.authenticated, snapshot:activeSnapshot,
    lookup:feedLoad?.lookup, tail:liveWindow, platforms:startupJournalPlatforms?.rows,
    recent:startupJournalPlatforms?.items, feed:startupFeedItems, hot:startupHot?.feed, lanes:platformPreview,
    failed:feedReadFailed || startupFeedBlocked || Boolean(activeSnapshot?.live_degraded),
    loading:initialFeedPending || hydrating || feedCatchingUp || Boolean(feedLoad && startupFeedBlocked)})
});
const button = document.getElementById('signin'), error = document.getElementById('login-error');
const passwordPanel = document.getElementById('login-password');
const passwordSubmit = document.getElementById('signin-password');
const passwordAvailability = document.getElementById('password-availability');
const loginMethods = document.getElementById('login-methods');
const changePanel = document.getElementById('login-change-password');
const passwordError = document.getElementById('password-login-error');
const changeError = document.getElementById('change-password-error');
const status = document.getElementById('cloud-status'), toolbar = document.getElementById('cloud-toolbar');
const accountForm = mountAccountForm(document, drive.accountEmailRequest);
let passwordSubmitting = false;
function showLoginPanel(mode='google') {
  accountForm.close();
  const changing = mode === 'change';
  loginMethods.hidden = changing;
  changePanel.hidden = !changing;
  if (changing) {
    changeError.textContent = '';
    document.getElementById('change-current').value = '';
    document.getElementById('change-new').value = '';
  } else {
    document.getElementById('login-password-input').value = '';
    passwordError.textContent = '';
  }
}
const pushPost=createPushPostCard(document,location,history);
pushPost.capture();
if (location.hash === '#/archive') location.replace('./archive/');
let generation = 0, booted = false, refreshTimer, response = null, snapshotDate, analysisDate, busy = false;
let sources=[], sourceRevision=0, currentAnalysis=null;
let publishedAnalytics=null;
let pendingCritical=new Map();
let hydrating=false, archiveDemanded=false;
const badge=document.getElementById('cloud-new');
let pendingCount=0, lastDetails=0, analysisPending=false, feedRenderPending=false;
const onPostsRoute=()=>['#/','#/feed'].includes(location.hash);
const onFeedRoute=()=>onPostsRoute() || location.hash==='#/dsns';
const onAnalytics=()=>location.hash==='#/analytics';
const deferArchiveHere=()=>onFeedRoute() || onAnalytics() ||
  ['#/comments','#/settings','#/personalization','#/profile','#/help'].includes(location.hash);
let analyticsDraw=0,warmedSnapshot=null,tonePending=null,usingArchiveTone=false;
let analyticsRecovery=null;
const analyticsReader=createAnalyticsReader({
  drive,registry:()=>sources,visible:onAnalytics,denied:error=>ArgusCloud.logout(error.message),
  fallback:()=>{if(initialFeedPending)demandHistory();},
  notify:()=>{
    if(analyticsRecovery)void recoverAnalyticsScores();
    if(!onAnalytics()||analyticsDraw)return;
    const session=generation;
    analyticsDraw=requestAnimationFrame(()=>{
      analyticsDraw=0;
      if(session!==generation||!onAnalytics()||!ArgusCloud.authenticated)return;
      if(booted&&root.querySelector('[data-argus-on-argus-live-analytics]'))redraw();
      scheduleChrome();
    });
  },
});
function analyticsView(){
  if(!onAnalytics()||!ArgusCloud.authenticated)return null;
  const view=analyticsReader.current();
  if(!view)return null;
  if(!initialFeedPending&&!startupFeedBlocked&&archivePhase==='ready'){
    const sequence=activeSnapshot?.liveSequence??activeSnapshot?.live_checkpoint?.last??0;
    if(view.snapshot.partial || usingArchiveTone)return null;
    if(analyticsRecovery && (analyticsRecovery.pending || view.loading && view.scores))return view;
    if(sequence>=view.snapshot.liveSequence && tonePending!==activeSnapshot &&
       (currentAnalysis||!view.scores||!analysisPending&&!hydrating)){
      usingArchiveTone=true;
      return null;
    }
  }
  return view;
}
function primeAnalytics(force=false){
  if(!ArgusCloud.authenticated)return;
  if(!initialFeedPending&&!startupFeedBlocked&&archivePhase==='ready')return;
  void analyticsReader.refresh(force);
  // Only older workers omitted preliminary grades. A complete new projection
  // needs no journal replay to finish the charts or to apply filters.
  const needsText=()=>{
    const snapshot=analyticsReader.current()?.snapshot;
    return snapshot?.projection && snapshot.toneRevision!==2;
  };
  if(onAnalytics() && initialFeedPending && !archiveDemanded && needsText()){
    const session=generation;
    setTimeout(()=>{
      if(session===generation && onAnalytics() && initialFeedPending && !archiveDemanded && needsText())demandHistory();
    },0);
  }
  if(onAnalytics()&&startupFeedItems)analyticsReader.useRecent(startupFeedItems);
}

function holdStartupPosts(path,hash,pending) {
  if(!pending || !path.startsWith('/api/posts?'))return false;
  const origin=new URLSearchParams(path.split('?')[1]).get('origin');
  return hash==='#/dsns'?origin==='dsns':['#/','#/feed'].includes(hash)&&['general','all'].includes(origin);
}
const unreadMax=5000, unreadAge=24*60*60*1000;
function createUnreadState(store,now=()=>Date.now()) {
  let scope='', marks=new Set(), candidates=new Set(), arrivals=new Map(), selected=new Set(), last=[];
  const valid=id=>typeof id==='string' && id.length>0 && id.length<=512;
  const eligible=p=>!p.sample&&valid(p.id)&&(p.platform!=='yandex'||!isYandexNewsroom(p))&&(p.origin==='general'||isOfficialSocialPost(p));
  const unread=id=>candidates.has(id) && !marks.has(id);
  const key=()=>scope?'argus-read-v1:'+scope:'';
  const save=()=>{
    try {if(key())store().setItem(key(),JSON.stringify([...marks].slice(-unreadMax)));}catch{}
  };
  return {
    reset(){scope='';marks=new Set();candidates=new Set();arrivals=new Map();selected=new Set();last=[];},
    bind(identity){
      const next=identity?.provider==='google' && identity.permissionId?'g:'+identity.permissionId:
        identity?.provider==='password' && identity.displayName?'p:'+identity.displayName.trim().toLowerCase():'';
      if(!next || scope===next)return;
      if(scope){marks.clear();selected.clear();last=[];}
      scope=next;
      try {
        const rows=JSON.parse(store().getItem(key())||'[]');
        if(Array.isArray(rows))marks=new Set([...rows.slice(-unreadMax).filter(valid),...marks]);
      } catch {}
      save();
    },
    observe(items,fresh=[]){
      const at=now(), since=at-unreadAge;
      for(const [id,time] of arrivals)if(time<since)arrivals.delete(id);
      for(const p of fresh)if(eligible(p))arrivals.set(p.id,at);
      while(arrivals.size>unreadMax)arrivals.delete(arrivals.keys().next().value);
      candidates=new Set();
      for(const p of items||[]){
        if(!eligible(p))continue;
        const date=Date.parse(p.published_at||p.publishedAt||p.discovered_at||p.observed_at);
        if(arrivals.has(p.id) || (date>=since && date<=at+60*60*1000))candidates.add(p.id);
      }
      // Drop selections for posts no longer eligible; no article data is persisted.
      for(const id of selected)if(!unread(id))selected.delete(id);
    },
    unread,
    count(){let n=0;for(const id of candidates)if(unread(id))n++;return n;},
    selected(id){return selected.has(id);},
    select(ids,checked){for(const id of ids)if(unread(id)){if(checked)selected.add(id);else selected.delete(id);}},
    mark(ids=candidates){
      const next=[];
      for(const id of ids)if(unread(id)){marks.add(id);next.push(id);selected.delete(id);}
      if(next.length){last=next;save();}
      return next.length;
    },
    canUndo(){return last.length>0;},
    undo(){for(const id of last)marks.delete(id);last=[];save();},
  };
}
const feedUnread=createUnreadState(()=>window.localStorage);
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
  const host = changePanel.hidden ? loginMethods : changePanel;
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
function syncLoginButtons() {
  button.disabled = !canUseGoogle();
  passwordSubmit.disabled = passwordSubmitting || !canUsePassword();
  passwordAvailability.textContent = canUsePassword() ? '' : 'Вхід за паролем тимчасово недоступний.';
  if (!button.disabled && loginWaitKind === 'boot') stopLoginWait('boot');
}
function redraw() {
  if (postReader.isOpen() && onFeedRoute()) { feedRenderPending=true; return; }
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
function applyPendingFeed() {
  pendingCount=0;badge.hidden=true;feedRenderPending=false;redraw();scheduleChrome();
}
badge.onclick=applyPendingFeed;
// Capture the real scroll container. A completed refresh below the fold must
// not require a new archive revision before the reader can see it at the top.
document.addEventListener('scroll',event=>{
  if(!feedRenderPending || !onFeedRoute() || readingOlder()) return;
  if(event.target===document || event.target===document.querySelector('.dashboard-shell__wrapper')) scheduleChrome();
},{capture:true,passive:true});
window.ArgusCloud = {
  control,analyticsView,primeAnalytics,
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
  response(path) {
    if(!response || !this.authenticated)return JSON.stringify({status:401,body:{error:'Увійдіть до Argus.'}});
    if(location.hash==='#/analytics' && ['/api/analytics/summary','/fixtures/regions.json'].includes(path.split('?')[0])){
      // Sidebar navigation also uses pushState, without a hashchange event.
      if(this.primeAnalytics)this.primeAnalytics();
      else if(initialFeedPending&&!archiveDemanded)demandHistory();
      const view=this.analyticsView?.();
      if(view)return view.read(path);
      if(path.split('?')[0]==='/fixtures/regions.json')return response(path);
      const {phase,error}=this.archiveSnapshot();
      if(phase!=='ready')return JSON.stringify({status:503,body:{error:error||'Завантаження аналітики…'}});
    }
    // Keep the archive available to the other tabs; the initial news feed waits for LIVE.
    if(holdStartupPosts(path,location.hash,initialFeedPending||startupFeedBlocked)) {
      const result=startupPublisherPosts(path)||startupSelectedPlatformPosts(path)||startupHotPosts(path)||startupPlatformPosts(path)||startupFeedResponse?.(path);
      if(!archiveDemanded) {
        const q=new URLSearchParams(path.split('?')[1]);
        const preview=(q.get('cursor')||startupSelectedPlatform)&&result?JSON.parse(result).body:null;
        startupSelectedHasMore=Boolean(startupSelectedPlatform&&preview?.nextCursor);
        if(q.get('unit')||q.get('search')||q.get('keyword')||q.get('from')||q.get('to')||
          q.get('cursor')&&!preview?.nextCursor) demandHistory();
      }
      return result||JSON.stringify({status:200,body:{posts:[]}});
    }
    return response(path);
  },
  archiveSnapshot() {
    if(location.hash==='#/analytics' && this?.analyticsView?.())
      return {snapshot:activeSnapshot,phase:archivePhase,analyticsReady:true,error:archiveError};
    // The compact base may predate the entire selected period. Only the
    // completed journal read (or a previously verified overlay) can show zero.
    if(location.hash==='#/analytics' && !(activeSnapshot?.liveSequence>0 && activeSnapshot.live_sha256)){
      if(initialFeedPending)return {snapshot:activeSnapshot,phase:'loading',error:''};
      if(feedReadFailed || activeSnapshot?.live_degraded)
        return {snapshot:activeSnapshot,phase:'error',error:archiveError||'Не вдалося завантажити останні зміни архіву.'};
    }
    // HomePage renders a skeleton for 'loading'. The verified feed-only
    // preview can render without unlocking the compact archive or other tabs.
    const phase=initialFeedPending&&onPostsRoute()?(startupFeedCounts?.general?'ready':'loading'):archivePhase;
    return {snapshot:activeSnapshot,phase,error:archiveError};
  },
  logout(message = '', options = {}) {
    postReader.close();
    if (!options.retainArchive) { bindArchiveScope(''); void clearArchiveCache(); void feedCache.clear(); }
    else feedCache.unbind();
    ragChat?.clear();
    television?.clear();
    maps?.clear();
    pendingCritical.clear();
    control.clear();
    feedUnread.reset();
    feedAutoMore.clear();
    comments.clear();
    analyticsReader.reset();warmedSnapshot=null;tonePending=null;usingArchiveTone=false;analyticsRecovery=null;
    if(analyticsDraw)cancelAnimationFrame(analyticsDraw);
    analyticsDraw=0;
    generation++; pendingCount=0; feedRenderPending=false; badge.hidden=true; lastDetails=0; clearInterval(refreshTimer); drive.clearSession({revoke:options.revoke===true}); reports.clear(); response = null;
    hydrating=false; archiveDemanded=false; analysisPending=false;
    this.keywords = createKeywords();
    pushPost.hide();
    activeSnapshot=undefined; analysisWarning=''; archivePhase='ready'; archiveError=''; feedReadFailed=false;feedCatchingUp=false;initialFeedPending=false;startupFeedBlocked=false;clearStartupFeed();recentIndexAvailable=false;recentStartup.reset();lastCompletePostRead=0;feedLoad=null; sources=[]; sourceRevision++; currentAnalysis=null;
    publishedAnalytics=null;
    document.querySelectorAll('.modal-overlay').forEach(el=>el.remove());
    this.authenticated = false;
    document.body.classList.remove('cloud-authenticated', 'cloud-menu-open', 'argus-filters-open', 'argus-has-filters');
    if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
    root.replaceChildren(); root.hidden = true; toolbar.hidden = true; login.hidden = false;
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
  sources=rows; activeSnapshot=snapshot; analysisWarning='';
  archivePhase=pendingArchive?'loading':'ready'; archiveError='';initialFeedPending=pendingArchive;archiveDemanded=!pendingArchive;
  startupFeedBlocked=false;clearStartupFeed();recentIndexAvailable=false;recentStartup.reset();lastCompletePostRead=0;
  update(snapshot,null,''); ArgusCloud.authenticated = true;
  document.body.classList.add('cloud-authenticated');
  login.hidden = true; root.hidden = false; toolbar.hidden = false; document.title = 'ARGUS';
  if (!location.hash || location.hash === '#/login' || location.hash === '#/') {
    history.replaceState(null, '', '#'+(control.preferences().startPage || 'feed'));
  }
  // Start the small authenticated request before the WASM or full archive.
  if(pendingArchive&&(onFeedRoute()||location.hash==='#/analytics')){
    void restoreCachedFeed(current);
    void requestStartupFeed(current);
  }
  // Prepare both Analytics tabs after authentication. Give the feed priority.
  if(pendingArchive){
    if(onAnalytics())primeAnalytics();
    else setTimeout(()=>{if(current===generation && onFeedRoute())primeAnalytics();},1500);
  }
  // Preferences load refreshes bindings. It must not put the boot notice back.
  void control.load().then(identity=>{
    if(current!==generation) return;
    feedUnread.bind(identity);
    if(startupFeedItems||liveWindow)refreshStartupView();
    const visible=status.textContent;
    update(activeSnapshot,currentAnalysis,analysisWarning);
    if(archivePhase==='loading'||archivePhase==='error') status.textContent=visible;
    control.apply();
    if(booted) window.dispatchEvent(new PopStateEvent('popstate'));
  }).catch(e=>optionalReadError(e,current,'Налаштування'));
  if (!booted) { await ensureApp(); await window.ArgusModule(); booted = true; }
  else window.dispatchEvent(new PopStateEvent('popstate'));
  control.apply();
  if (current !== generation) {root.replaceChildren(); return;}
  let lastRefresh=0;
  refreshTimer = setInterval(() => {
    if(document.hidden)return;
    if(onAnalytics())primeAnalytics();
    if(feedLoad && (onFeedRoute() || location.hash==='#/analytics' || reports.isMounted()))scheduleChrome();
    if(initialFeedPending||startupFeedBlocked)void requestStartupFeed(current);
    if(Date.now()-lastRefresh>=control.preferences().refreshSeconds*1000){lastRefresh=Date.now();void refresh({scheduled:true});}
  }, 1000);
  if(pendingArchive) {
    if(!deferArchiveHere())demandHistory();
    else void ArgusCloud.keywords.refresh();
    void refreshSources(current);
  }
  else void refreshAnalysis(snapshot,current);
}
function optionalReadError(error,current,label) {
  if(current!==generation) return;
  if(error.status===401) ArgusCloud.logout(error.message);
  else status.textContent=label+': '+error.message;
}
let sourcesFlight=null;
function refreshSources(current) {
  if(sourcesFlight?.generation===current) return sourcesFlight.promise;
  const revision=sourceRevision;
  const promise=drive.readSources().then(rows=>{
    if(current!==generation || revision!==sourceRevision || JSON.stringify(rows)===JSON.stringify(sources)) return;
    sources=rows; sourceRevision++;
    update(activeSnapshot,currentAnalysis,analysisWarning);
    if(onFeedRoute()&&(startupFeedItems||liveWindow))refreshStartupView();
    if(location.hash==='#/dsns'||location.hash==='#/analytics'){
      const view=root.querySelector('[data-argus-on-argus-dsns-units]');
      if(view){
        const options=JSON.parse(response('/api/dsns/units')).body;
        view.dispatchEvent(new CustomEvent('argus-dsns-units',{detail:JSON.stringify(options)}));
      }
      redraw();
    }else if(location.hash==='#/sources')redraw();
  }).catch(e=>optionalReadError(e,current,'Джерела')).finally(()=>{
    if(sourcesFlight?.promise===promise) sourcesFlight=null;
  });
  sourcesFlight={generation:current,promise};
  return promise;
}
function applyInitialArchive(snapshot) {
  if(snapshot===activeSnapshot || (!snapshot.items.length && activeSnapshot?.items?.length)) return;
  activeSnapshot=snapshot; publishedAnalytics=null;
  if(!initialFeedPending)feedUnread.observe(snapshot.items);
  archivePhase='ready'; archiveError='';
  update(snapshot,null,'');
  redraw();
}
function clearStartupFeed() {
  startupFeedResponse=null;startupFeedCounts=null;startupFeedItems=null;startupFeedSource='';startupFeedHead=null;
  startupJournalPlatforms=null;startupScopedResponses.clear();
  startupHot=null;startupHotAttempt=null;liveWindow=null;nextTailRead=0;startupTailFlight=null;
  startupSelectedPlatform='';startupSelectedHasMore=false;platformPreview.reset();platformResponses.clear();
}
function startupResponse(items,head=startupFeedHead,tail=liveWindow) {
  items=mergeLiveFeedRows(items,head,tail);
  return createWorkspaceData({items,packages:[]},null,sources,null,control.preferences());
}
function startupPublisherPosts(path) {
  const q=new URL(path,'https://argus.invalid').searchParams;
  const wanted=['all','general'].includes(q.get('origin'))&&[null,'','all','telegram'].includes(q.get('platform'))&&
    /^(?:@?(?:lachentyt|ssternenko)|лачен(?: пише)?|(?:сергій )?стерненко|sternenko)$/iu.test((q.get('search')||'').trim());
  if(feedLoad)feedLoad.publisherSearch=wanted;
  if(!wanted)return null;
  const preview=feedLoad?.preview, head=startupFeedHead;
  if(preview&&head&&preview.last===head.last&&preview.sha!==head.sha)return null;
  const base=preview?.baseRows()||activeSnapshot?.items;
  if(!base?.length&&!preview)return null;
  startupSelectedPlatform='';
  // Only originals in these two channels may extend a startup search. Keep
  // preview data out of other queries, reports, unread counts and checkpoints.
  const picked=new Map();
  const select=row=>{
    if(row.platform==='telegram'&&row.origin==='general'&&!row.sample&&
       /^https:\/\/(?:t\.me|telegram\.me)\/(?:s\/)?(?:lachentyt|ssternenko)\/\d+\/?$/i.test(row.url)&&
       row.source_match!=='search_query_only'&&row.capture_mode!=='search_preview')picked.set(row.id,row);
    else picked.delete(row.id);
  };
  for(const row of base||[])select(row);
  const indexed=currentPlatformIndex('telegram');
  const newer=preview&&preview.last>(head?.last??0);
  if(newer)for(const row of indexed)picked.set(row.id,row);
  if(preview)for(const row of preview.publisherUpdates()){
    if(row.platform==='telegram'||picked.has(row.id))select(row);
  }
  if(!newer)for(const row of indexed)picked.set(row.id,row);
  return startupResponse([...picked.values()],newer?preview:head)(path);
}
const platformPreview=createPlatformPreviewCache(drive.readPlatformFeed);
const platformResponses=new Map();
let startupSelectedPlatform='',startupSelectedHasMore=false;
const sparsePlatforms=new Set(['facebook','instagram','vk','x','yandex']);
function requestSelectedPlatform(current,platform) {
  if(!drive.hasPlatformFeed(platform))return;
  const pending=platformPreview.request(platform,()=>{
    if(current===generation)scheduleChrome();
    if(current===generation&&platform===startupSelectedPlatform&&onFeedRoute()&&booted&&!readingOlder())redraw();
  },error=>{
    if(current===generation&&error?.status===401)ArgusCloud.logout(error.message);
  });
  // If the first page has no cursor, scrolling cannot request history. Give the
  // verified lane first chance, then recover a missing, empty or stale short index.
  if(!sparsePlatforms.has(platform)||archiveDemanded)return;
  void Promise.resolve(pending).then(()=>{
    if(current!==generation||!initialFeedPending||archiveDemanded||platform!==startupSelectedPlatform||
       !onFeedRoute()||location.hash==='#/dsns'||startupSelectedHasMore)return;
    const lane=platformPreview.peek(platform);
    if(!lane?.items.length || (lane.items.length<=50 && (lane.head?.last??0)<(startupFeedHead?.last??0)))
      demandHistory();
  });
}
function currentPlatformIndex(platform) {
  const key=hotHeadKey(startupFeedHead);
  const journal=key&&hotHeadKey(startupJournalPlatforms?.head)===key
    ?startupJournalPlatforms.rows.get(platform):null;
  const hot=key&&startupHot?.key===key?startupHot.feed:null;
  // Keep the compact writer's revision last, including moves to another platform.
  return [...(journal||[]),...(hot?.byPlatform.get(platform)||[]),...(hot?.items||[]),...(startupFeedItems||[])];
}
function startupSelectedPlatformPosts(path) {
  const q=new URL(path,'https://argus.invalid').searchParams;
  const platform=q.get('platform'), origin=q.get('origin');
  startupSelectedPlatform=drive.hasPlatformFeed(platform)?platform:'';
  if(!startupSelectedPlatform||!['general','dsns','all'].includes(origin))return null;
  requestSelectedPlatform(generation,platform);
  const projected=platformPreview.peek(platform);
  // A quiet feed may be absent from all compact indexes. Use only checked
  // journal revisions, never the unverified remainder or the older base.
  const replay=sparsePlatforms.has(platform)?feedLoad?.preview:null;
  const preview=replay&&![startupFeedHead,projected?.head,liveWindow?.head].some(
    ref=>ref?.last===replay.last&&ref.sha!==replay.sha)?replay:null;
  const pages=preview?feedLoad.pages:0;
  const cached=platformResponses.get(platform);
  if(cached&&cached.lane===projected&&cached.base===startupFeedResponse&&
     cached.preview===preview&&cached.pages===pages)return cached.response(path);
  const extra=preview?.platformRows?.(platform)||[];
  if(!projected&&!extra.length&&!(preview?.last>(startupFeedHead?.last||0)))return null;
  const lane=projected||{items:[],head:null};
  let items=lane.items, head=lane.head, tail=liveWindow;
  // Apply each source in journal order. At matching revisions the compact
  // writer takes precedence. Events newer than every index are applied last.
  function advance(next,merge){
    if(tail){
      items=mergeLiveFeedRows(items,head,{...tail,entries:tail.entries.filter(e=>e.sequence<=next.last)});
      tail={...tail,entries:tail.entries.filter(e=>e.sequence>next.last)};
    }
    items=merge(items);
    head=next;
  }
  if(preview&&preview.last<=(head?.last||0))items=startupPlatformRows(items,extra,platform);
  else if(preview&&preview.last<=(startupFeedHead?.last||0))
    advance(preview,rows=>preview.applyPlatform(platform,rows));
  const ahead=(startupFeedHead?.last??0)>(head?.last??0);
  if(startupFeedHead&&(ahead||hotHeadKey(startupFeedHead)===hotHeadKey(head)))
    advance(startupFeedHead,rows=>startupPlatformRows(currentPlatformIndex(platform),rows,platform));
  if(preview&&preview.last>(head?.last||0))
    advance(preview,rows=>preview.applyPlatform(platform,rows));
  const scoped=startupResponse(items,head,tail);
  platformResponses.set(platform,{lane:projected,base:startupFeedResponse,preview,pages,response:scoped});
  return scoped(path);
}
function startupPlatformPosts(path) {
  if(!startupJournalPlatforms||!startupFeedItems)return null;
  const query=new URL(path,'https://argus.invalid').searchParams;
  const platform=query.get('platform');
  const extra=startupJournalPlatforms.rows.get(platform);
  const head=startupJournalPlatforms.head;
  if(!extra||!head||head.last!==startupFeedHead?.last||head.sha!==startupFeedHead?.sha)return null;
  let cached=startupScopedResponses.get(platform);
  if(cached?.base!==startupFeedResponse){
    const items=startupPlatformRows(startupFeedItems,extra,platform);
    cached={base:startupFeedResponse,response:startupResponse(items)};
    startupScopedResponses.set(platform,cached);
  }
  return cached.response(path);
}
let startupJournalPlatforms=null;
const startupScopedResponses=new Map();
function publishStartupFeed(items,current,source,head,platforms=null) {
  if(current!==generation||!(initialFeedPending||startupFeedBlocked)||!items.length)return;
  const sequence=head?.last||0, prior=startupFeedHead?.last||0;
  if(startupFeedSource && (sequence<prior ||
     sequence===prior && startupFeedHead?.sha!==head?.sha))return;
  if(source==='journal'&&head){
    // The journal's general rows include Telegram and RSS even when there
    // is no dedicated platform projection. Retain them for the reader.
    startupJournalPlatforms={head,rows:platforms??new Map(),items};
    startupScopedResponses.clear();
    startupHot?.responses.clear();
    scheduleChrome();
  }
  if(source==='journal'&&['index','cache'].includes(startupFeedSource)){
    if(platforms?.size)refreshStartupView();
    return;
  }
  // Preview only: never pass this bounded slice to Analytics, reports,
  // the AI archive or unread processing as a complete archive.
  startupFeedItems=items;
  startupFeedSource=source;startupFeedHead=head;
  refreshStartupView();
}
function currentOfficialSocialRows(){
  const key=hotHeadKey(startupFeedHead);
  if(!key)return [];
  return officialSocialRows(
    hotHeadKey(startupJournalPlatforms?.head)===key?startupJournalPlatforms.rows:null,
    startupHot?.key===key?startupHot.feed.byPlatform:null
  );
}
function refreshStartupView(){
  // The compact writer index wins if a supplemental row has since been reclassified.
  const base=[...currentOfficialSocialRows(),...(startupFeedItems||[])];
  const items=mergeLiveFeedRows([...new Map(base.map(row=>[row.id,row])).values()],startupFeedHead,liveWindow);
  startupFeedResponse=createWorkspaceData({items,packages:[]},null,sources,null,control.preferences());
  if(!archiveDemanded)feedUnread.observe(items);
  startupFeedCounts={general:items.filter(p=>!p.sample&&(p.platform!=='yandex'||!isYandexNewsroom(p))).length,
    dsns:items.filter(p=>!p.sample&&p.origin==='dsns'&&p.platform!=='rutube').length};
  if(onFeedRoute()&&booted){
    if(readingOlder()||document.querySelector('.modal-overlay'))feedRenderPending=true;
    else redraw();
  }
  scheduleChrome();
}
let startupHot=null,startupHotAttempt=null;
function hotHeadKey(head) {
  return head?head.id+':'+head.first+':'+head.last+':'+head.sha:'';
}
function startupHotPosts(path) {
  if(!startupHot||startupHot.key!==hotHeadKey(startupFeedHead))return null;
  const query=new URL(path,'https://argus.invalid').searchParams;
  const origin=query.get('origin'), platform=query.get('platform');
  if(!['general','dsns','all'].includes(origin)||platform==='reddit')return null;
  const scope=platform&&platform!=='all'?platform:'all', scopeKey=origin+':'+scope;
  const {items,byPlatform}=startupHot.feed;
  if(startupHot.base!==startupFeedResponse){
    startupHot.base=startupFeedResponse;
    startupHot.responses.clear();
  }
  if(!startupHot.responses.has(scopeKey)){
    if(origin==='all'){
      const rows=scope==='all'?[...currentOfficialSocialRows(),...items,...startupFeedItems]
        :startupPlatformRows(currentPlatformIndex(scope),[],scope);
      const scoped=startupResponse(rows);
      startupHot.responses.set(scopeKey,scoped);
      return scoped(path);
    }
    const compact=startupFeedItems.filter(post=>post.origin===origin&&post.published_at&&!post.priorityPreview);
    const priority=startupFeedItems.filter(post=>post.origin===origin&&post.priorityPreview);
    const hot=items.filter(post=>post.origin===origin&&post.published_at);
    const undated=items.filter(post=>post.origin===origin&&!post.published_at);
    // Any issued compact cursor must have the same anchor and predecessor
    // sequence in HOT. Check the whole visible prefix per origin: a shorter
    // DSNS extension cannot invalidate a compatible General extension.
    const samePrefix=compact.slice(0,hot.length).every((post,i)=>post.id===hot[i]?.id&&
      post.published_at===hot[i].published_at);
    if(!samePrefix||(scope==='all'&&hot.length<compact.length))return null;
    const journal=hotHeadKey(startupJournalPlatforms?.head)===startupHot.key
      ?startupJournalPlatforms.rows.get(scope)||[]:[];
    const supplemental=[...journal,...(byPlatform.get(scope)||[])].filter(post=>post.origin===origin||(origin==='general'&&post.origin==='unknown'));
    const unclassified=origin==='general'
      ?[...startupFeedItems,...items].filter(post=>post.origin==='unknown'):[];
    const main=[...(hot.length>=compact.length?hot:compact),...undated,...unclassified,...priority];
    const rows=scope==='all'?main:startupPlatformRows(main,supplemental,scope);
    if(!rows.length)return null;
    startupHot.responses.set(scopeKey,startupResponse(rows));
  }
  return startupHot.responses.get(scopeKey)(path);
}
function requestHotStartupFeed(current,head) {
  const key=hotHeadKey(head);
  if(!key||startupHotAttempt?.key===key)return;
  const attempt={key};startupHotAttempt=attempt;
  // The small, already validated index paints first. Only then allow the
  // optional larger cursor seed to run, independently of the archive replay.
  setTimeout(async ()=>{
    const active=()=>current===generation&&startupHotAttempt===attempt&&
      key===hotHeadKey(startupFeedHead)&&(initialFeedPending||startupFeedBlocked)&&onFeedRoute();
    if(!active())return;
    try{
      const feed=await drive.readHotFeed();
      if(!active()||!feed?.items.length||key!==hotHeadKey(feed.head))return;
      startupHot={feed,key,base:null,responses:new Map()};
      refreshStartupView();
    }catch(error){
      if(active()&&error.status===401)ArgusCloud.logout(error.message);
    }
  },350);
}
async function restoreCachedFeed(current) {
  try {
    const envelope=await feedCache.read();
    if(!envelope||current!==generation||!ArgusCloud.authenticated||(!onFeedRoute()&&location.hash!=='#/analytics')||startupFeedSource)return;
    const cached=await drive.verifyRecentFeed(envelope);
    if(current===generation&&!startupFeedSource)publishStartupFeed(cached.items,current,'cache',cached.head);
  } catch { /* Network verification runs independently. */ }
}
let liveWindow=null,nextTailRead=0,startupTailFlight=null;
function requestBoundedTail(current) {
  // Selecting a sparse platform can start a long archive replay. Its head
  // is fixed at startup, so keep polling verified live pages independently.
  // Preview rows stay outside the archive, unread marks and reports.
  if(startupTailFlight||Date.now()<nextTailRead||!onFeedRoute())return;
  const duringReplay=archiveDemanded&&initialFeedPending&&!startupFeedBlocked;
  const flight=drive.readRecentTail(liveWindow).then(result=>{
    if(current!==generation||!(initialFeedPending||startupFeedBlocked)||!onFeedRoute())return;
    nextTailRead=Date.now()+(duringReplay?60000:30000);
    if(!result||result===liveWindow)return;
    liveWindow=result;
    refreshStartupView();
  }).catch(error=>{
    if(current!==generation)return;
    nextTailRead=Date.now()+(duringReplay?60000:12000);
    if(error?.status===401)ArgusCloud.logout(error.message);
  }).finally(()=>{if(startupTailFlight===flight)startupTailFlight=null;});
  startupTailFlight=flight;
}
function demandHistory() {
  if(archiveDemanded||!ArgusCloud.authenticated)return;
  archiveDemanded=true;
  void hydrateWorkspace(generation);
}
const recentStartup=createRecentFeedRetry(drive.readRecentFeed);
async function requestStartupFeed(current) {
  if(current!==generation||!ArgusCloud.authenticated||!(initialFeedPending||startupFeedBlocked))return;
  if(onFeedRoute()){
    requestSelectedPlatform(current,startupSelectedPlatform);
    requestBoundedTail(current);
  }else if(location.hash!=='#/analytics')return;
  // This is only the bounded feed preview. The separate Analytics reader
  // verifies its own projection and cannot promote these rows to history.
  try{
    const index=await recentStartup.tryRead();
    if(current!==generation||!(initialFeedPending||startupFeedBlocked))return;
    if(index?.items?.length){
      recentIndexAvailable=true;
      if(index.envelope)void feedCache.remember(index.envelope);
      publishStartupFeed(index.items,current,'index',index.head);
      if(onFeedRoute())requestHotStartupFeed(current,index.head);
    }
  }catch(e){
    if(current===generation&&e.status===401)ArgusCloud.logout(e.message);
    // Failed, absent or not-yet-published indexes retry independently of archive hydration.
  }
}
async function hydrateWorkspace(current) {
  if(hydrating) return;
  hydrating=true;
  feedReadFailed=false;feedCatchingUp=true;
  const load=startFeedLoad(current,true);
  try {
    const basePromise=drive.readVerifiedBase();
    const livePromise=drive.readArchive(basePromise,load.progress,(items,head,platforms)=>
      publishStartupFeed(items,current,'journal',head,platforms));
    void livePromise.catch(()=>{});
    const base=await basePromise;
    if(current!==generation) return;
    if(base.items.length) applyInitialArchive(base);
    const snapshot=await livePromise;
    load.finish();
    if(current!==generation) return;
    const same=snapshot===activeSnapshot;
    feedCatchingUp=false;initialFeedPending=false;
    startupFeedBlocked=Boolean(snapshot.live_degraded);
    if(!startupFeedBlocked){clearStartupFeed();lastCompletePostRead=Date.now();}
    if(snapshot!==base && !snapshot.live_degraded){
      const prior=new Set(base.items.map(post=>post.id));
      feedUnread.observe(snapshot.items,snapshot.items.filter(post=>!prior.has(post.id)));
    }
    applyInitialArchive(snapshot);
    if(same)reports.update(snapshot,currentAnalysis,{completeAt:!snapshot.live_degraded?lastCompletePostRead:0});
    archivePhase='ready'; archiveError='';
    if(same){feedUnread.observe(snapshot.items);if(onFeedRoute()||location.hash==='#/analytics')redraw();}
    scheduleChrome();
    ArgusCloud.syncAiArchive?.(activeSnapshot);
    analysisPending=true;
    void refreshAnalysis(activeSnapshot,current)
      .catch(e=>optionalReadError(e,current,'Аналітика'))
      .finally(()=>{
        if(current!==generation)return;
        analysisPending=false;
        if(location.hash==='#/analytics' && ArgusCloud.analyticsView && !currentAnalysis && analyticsReader.current())redraw();
      });
    void ArgusCloud.keywords.refresh();
  } catch(e) {
    if(current!==generation) return;
    initialFeedPending=false;feedCatchingUp=false;startupFeedBlocked=true;
    if([401,403,404].includes(e.status)) ArgusCloud.logout(e.message);
    else if(activeSnapshot?.items?.length) {
      feedReadFailed=true;status.textContent=e.message;
      feedUnread.observe(activeSnapshot.items);
      if(onFeedRoute()||location.hash==='#/analytics')redraw();
      scheduleChrome();
    }
    else {
      archivePhase='error';
      archiveError=e.message || 'Не вдалося завантажити архів. Спробуйте «Оновити».';
      status.textContent=archiveError;
      ArgusCloud.syncAiArchive?.(activeSnapshot);
      if(onFeedRoute()||location.hash==='#/analytics')redraw();
    }
  } finally {
    load.finish();
    if(current===generation){hydrating=false;feedCatchingUp=false;scheduleChrome();}
  }
}
function update(snapshot,analysis,warning='') {
  ragChat?.update(snapshot);
  currentAnalysis=analysis;
  if(snapshot.items.length&&snapshot!==warmedSnapshot){
    warmedSnapshot=snapshot;
    const current=generation;
    tonePending=snapshot;
    const done=()=>{
      if(current!==generation || snapshot!==tonePending)return;
      tonePending=null;
      if(booted && onAnalytics() && !initialFeedPending && !usingArchiveTone && analyticsReader.current())redraw();
    };
    void warmPostTone(snapshot.items,{active:()=>generation===current&&snapshot===activeSnapshot}).then(done,done);
  }
  response = createWorkspaceData(snapshot,analysis,sources,publishedAnalytics,control.preferences()); snapshotDate = snapshot.updated_at; analysisDate=analysis?.updated_at;
  if(analyticsRecovery){
    if(analyticsRecovery.snapshot!==snapshot || analyticsRecovery.analysis!==analysis)analyticsRecovery=null;
    else if(analyticsRecovery.checked)response.replaceAnalyticsScores(analyticsRecovery.checked);
  }
  reports.update(snapshot,analysis,{completeAt:!initialFeedPending && !feedCatchingUp?lastCompletePostRead:0});
  ArgusCloud.syncAiArchive?.(snapshot);
  const tail = snapshot?.live_degraded ? ' · Живий хвіст архіву недоступний, показано перевірений зріз' : '';
  status.textContent = 'Оновлено: ' +
    (snapshotDate ? new Date(snapshotDate).toLocaleString('uk-UA') : 'архів порожній') + tail + (warning?' · '+warning:'');
  scheduleChrome();
}
let analysisWarning='', activeSnapshot, archivePhase='ready', archiveError='', feedReadFailed=false, feedCatchingUp=false;
let feedLoad=null, initialFeedPending=false, startupFeedBlocked=false, startupFeedResponse=null, startupFeedCounts=null;
let startupFeedItems=null,startupFeedSource='',startupFeedHead=null,recentIndexAvailable=false,lastCompletePostRead=0;
function startFeedLoad(current,initial=false) {
  const load={started:Date.now(),initial,verified:0,total:0,pages:0};
  feedLoad=load;scheduleChrome();
  return {
    progress(value,lookup,preview){
      if(current!==generation || feedLoad!==load)return;
      load.lookup=lookup;
      load.preview=preview;
      load.offset??=value.verified;
      load.offset+=value.skipped||0;
      Object.assign(load,value);scheduleChrome();
      if((load.publisherSearch||sparsePlatforms.has(startupSelectedPlatform))&&
          onFeedRoute()&&booted&&(!load.nextPublisherDraw||Date.now()>=load.nextPublisherDraw)){
        load.nextPublisherDraw=Date.now()+15000;
        if(readingOlder()||document.querySelector('.modal-overlay'))feedRenderPending=true;
        else redraw();
      }
    },
    finish(){
      if(load.preview)for(const [platform,cached] of platformResponses)
        if(cached.preview===load.preview)platformResponses.delete(platform);
      delete load.lookup;delete load.preview;
      if(current===generation && feedLoad===load){feedLoad=null;scheduleChrome();}
    },
  };
}
// A verified projection can finish reading TypeSafe before or after the
// full archive. Recheck each missing score against the complete row and
// keep the result local to Analytics, never reports or critical alerts.
async function recoverAnalyticsScores(){
  const target=analyticsRecovery;
  if(!target || target.snapshot!==activeSnapshot || !drive.checksum || !ArgusCloud.authenticated)return;
  const {snapshot,analysis}=target,view=analyticsReader.current(),scores=view?.scores;
  const sequence=snapshot.liveSequence??snapshot.live_checkpoint?.last??0;
  const digest=snapshot.live_sha256??snapshot.live_checkpoint?.sha;
  const valid=()=>analyticsRecovery===target && activeSnapshot===snapshot && currentAnalysis===analysis && ArgusCloud.authenticated &&
    analyticsReader.current()===view && view.scores===scores && !view.loading && !view.stale && !view.scoreError;
  if(!view?.snapshot.projection || !scores?.snapshot_sha256 || scores.incomplete || target.attempt===scores ||
     scores.snapshot_sha256!==view.snapshot.snapshot_sha256 || sequence<view.snapshot.liveSequence ||
     (sequence===view.snapshot.liveSequence && sequence && digest!==view.snapshot.live_sha256) || !valid())return;
  target.attempt=scores;
  const present=analysis?.assessments||{};
  const items=snapshot.items.filter(row=>!row.sample && !Object.hasOwn(present,row.id) && assessment(scores,row.id));
  target.pending=items.length>0;
  if(!items.length)return;
  try{
    // No snapshot digest on this subset, even when both readers share a base.
    const checked=await analysisForArchive(scores,{items},drive.checksum);
    if(!valid() || !Object.keys(checked.assessments).length)return;
    const cached={...checked,snapshot_sha256:snapshot.snapshot_sha256};
    target.checked={...recoverArchiveScores(snapshot,{snapshot,analysis:cached},analysis),incomplete:true};
    response.replaceAnalyticsScores(target.checked);
  }catch(error){
    if(analyticsRecovery===target && [401,403].includes(error?.status))ArgusCloud.logout(error.message);
  }finally{
    if(analyticsRecovery===target && target.attempt===scores){
      target.pending=false;
      if(booted && onAnalytics())redraw();
    }
  }
}
async function refreshAnalysis(snapshot,current) {
  const [scores,statistics]=await Promise.allSettled([
    drive.readAnalysis(snapshot),drive.readPublishedAnalytics(snapshot)
  ]);
  if(current!==generation)return;
  for(const result of [scores,statistics]){
    if(result.status==='rejected'&&([401,403].includes(result.reason?.status)||result.reason?.name==='AbortError')){
      if(analyticsRecovery?.checked)response.replaceAnalyticsScores(currentAnalysis);
      analyticsRecovery=null;
      throw result.reason;
    }
  }
  let analysis=scores.value, published=statistics.value??null, warning='';
  if(snapshot!==activeSnapshot){
    // Avoid starving Analytics if a delivery overtakes every slow score read.
    analysis=unchangedScores(snapshot,activeSnapshot,analysis);
    snapshot=activeSnapshot;
    published=publishedAnalytics;
    if(!analysis)return;
  }
  const incomplete=scores.status==='rejected' || analysis?.incomplete;
  if(incomplete){
    analysis=recoverArchiveScores(snapshot,{snapshot:activeSnapshot,analysis:currentAnalysis},analysis);
    warning=analysis?'Завантажено частину перевірених оцінок.':'Оцінки тимчасово недоступні.';
  }
  if(statistics.status==='rejected')warning||='Статистику розраховано з перевіреного архіву.';
  for(const [id,post] of pendingCritical) {
    const a=assessment(analysis,id);
    if(a){if(a.critical?.value===true)control.observePosts([{...post,critical:true}]);pendingCritical.delete(id);}
  }
  const changed=analysis!==currentAnalysis || warning!==analysisWarning || published!==publishedAnalytics;
  if(changed) {
    publishedAnalytics=published;
    analysisWarning=warning;
    update(snapshot,analysis,warning);
  }
  if(incomplete && !snapshot.partial && !snapshot.projection && !snapshot.live_degraded){
    analyticsRecovery??={snapshot,analysis};
    void recoverAnalyticsScores();
  }else analyticsRecovery=null;
  if(changed && booted && (location.hash==='#/analytics' || !readingOlder()))redraw();
}
async function refresh({scheduled=false}={}) {
  if(!ArgusCloud.authenticated) return;
  const current=generation;
  // Comment revisions do not depend on the post archive hydration/refresh.
  if(location.hash==='#/comments') void comments.refresh().catch(e=>{
    if(current===generation&&location.hash==='#/comments')status.textContent=e.message;
  });
  if(location.hash==='#/analytics')ArgusCloud.primeAnalytics?.(!scheduled);
  if(!archiveDemanded&&deferArchiveHere()){
    if(onFeedRoute())void requestStartupFeed(current);
    return;
  }
  if(busy || hydrating) return;
  busy=true;
  const load=startFeedLoad(current);
  void ArgusCloud.keywords.refresh();
  try {
    const details=Date.now()-lastDetails>=60000;
    if(scheduled&&!details&&onFeedRoute()&&recentIndexAvailable&&activeSnapshot&&!activeSnapshot.live_degraded&&
       Date.now()-lastCompletePostRead<90000) {
      let index;
      try {index=await drive.readRecentFeed();}catch(e){if(e.status===401)throw e;}
      if(current!==generation)return;
      const last=activeSnapshot.liveSequence||activeSnapshot.live_checkpoint?.last;
      const sha=activeSnapshot.live_sha256||activeSnapshot.live_checkpoint?.sha;
      if(index?.head&&index.head.last===last&&index.head.sha===sha)return;
    }
    const snapshot=await drive.readArchive(undefined,startupFeedBlocked?load.progress:undefined);
    if (current !== generation) return;
    const retry=feedReadFailed || archivePhase==='error';
    feedReadFailed=false;
    const unblock=!!startupFeedBlocked&&!snapshot.live_degraded;
    if(!snapshot.live_degraded)lastCompletePostRead=Date.now();
    if(snapshot===activeSnapshot)reports.update(snapshot,currentAnalysis,{completeAt:!snapshot.live_degraded?lastCompletePostRead:0});
    if(unblock){startupFeedBlocked=false;clearStartupFeed();}
    scheduleChrome();
    if(unblock&&snapshot===activeSnapshot&&onFeedRoute())redraw();
    if(retry&&snapshot===activeSnapshot){
      archivePhase='ready'; archiveError='';
      if(location.hash==='#/analytics')redraw();
    }
    if(snapshot!==activeSnapshot && (snapshot.items.length || !activeSnapshot?.items?.length)) {
      archivePhase='ready'; archiveError='';
      const ids=new Set((activeSnapshot?.items||[]).map(p=>p.id));
      const fresh=snapshot.items.filter(p=>!ids.has(p.id));
      feedUnread.observe(snapshot.items,fresh);
      if(control.preferences().notifications.priority==='critical') {
        for(const p of fresh)pendingCritical.set(p.id,p);
        while(pendingCritical.size>1000)pendingCritical.delete(pendingCritical.keys().next().value);
      } else control.observePosts(fresh);
      pendingCount+=snapshot.items.filter(p=>!p.sample && !ids.has(p.id)).length;
      badge.hidden=pendingCount===0; badge.textContent='Нові публікації · '+pendingCount;
      const retained=currentAnalysis?unchangedScores(activeSnapshot,snapshot,currentAnalysis):null;
      activeSnapshot=snapshot;
      publishedAnalytics=null;
      update(snapshot,retained);
      if(onFeedRoute()) {
        if(readingOlder() || document.querySelector('.modal-overlay')) feedRenderPending=true;
        else if (feedRenderPending) applyPendingFeed();
        else redraw();
      } else if(location.hash==='#/analytics' || !readingOlder()) redraw();
      lastDetails=0;
    }
    if((details || lastDetails===0) && !analysisPending) {
      lastDetails=Date.now(); analysisPending=true;
      void refreshSources(current);
      if(control.preferences().notifications.errors) {
        void drive.readMonitor().then(value=>{
          if(current===generation) control.observeErrors(value);
        }).catch(e=>optionalReadError(e,current,'Сповіщення'));
      }
      void refreshAnalysis(activeSnapshot,current)
        .catch(e=>optionalReadError(e,current,'Аналітика'))
        .finally(()=>{if(current===generation) analysisPending=false;});
    }
  } catch(e) {
    if (current === generation) {
      if ([401,403,404].includes(e.status)) ArgusCloud.logout(e.message);
      else {
        status.textContent=e.message;feedReadFailed=true;scheduleChrome();
        if(!activeSnapshot?.items?.length) {
          archivePhase='error'; archiveError=e.message;
          ArgusCloud.syncAiArchive?.(activeSnapshot);
          if(location.hash==='#/' || location.hash==='#/feed') redraw();
        }
        if(location.hash==='#/analytics')redraw();
      }
    }
  } finally {load.finish();busy = false;}
}
async function openAuthenticatedSession(current) {
  await enterWorkspace(drive.emptyArchive(), [], current, {pendingArchive:true});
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
    void feedCache.clear();
    startLoginWait('open', 'Відкриваю систему', drive.DRIVE_TIMEOUT_MS);
    await openAuthenticatedSession(current);
  } catch(e) {if (current === generation) ArgusCloud.logout(e.message);}
  finally {stopLoginWait(); syncLoginButtons();}
};
document.getElementById('change-password-logout').onclick = () => ArgusCloud.logout('',{revoke:true});
passwordPanel.addEventListener('submit', async event => {
  event.preventDefault();
  if(passwordSubmitting || !canUsePassword()) return;
  passwordSubmitting = true;
  const current = generation;
  syncLoginButtons();
  passwordError.textContent = '';
  startLoginWait('password', 'Вхід за електронною адресою', drive.AUTH_TIMEOUT_MS);
  try {
    const username = document.getElementById('login-username').value;
    const result = await drive.passwordSignIn(
      username,
      document.getElementById('login-password-input').value,
    );
    if (current !== generation) return;
    bindArchiveScope('password:' + (result.account_id || username.trim().toLocaleLowerCase('uk-UA')));
    if(result.must_change_password || drive.requiresPasswordChange())void feedCache.clear();
    else void feedCache.bind(result.account_id);
    document.getElementById('login-password-input').value = '';
    if (result.must_change_password || drive.requiresPasswordChange()) {
      showLoginPanel('change');
      return;
    }
    startLoginWait('open', 'Відкриваю систему', drive.DRIVE_TIMEOUT_MS);
    await openAuthenticatedSession(current);
  } catch(e) {
    if (current === generation) passwordError.textContent = e.message;
  } finally {passwordSubmitting = false; stopLoginWait(); syncLoginButtons();}
});
changePanel.addEventListener('submit', async event => {
  event.preventDefault();
  const current = generation;
  const submit = changePanel.querySelector('button[type=submit]');
  submit.disabled = true; changeError.textContent = '';
  startLoginWait('password', 'Зміна пароля', drive.AUTH_TIMEOUT_MS);
  try {
    const result=await drive.changePassword(
      document.getElementById('change-current').value,
      document.getElementById('change-new').value,
    );
    document.getElementById('change-current').value = '';
    document.getElementById('change-new').value = '';
    if (current !== generation) return;
    void feedCache.bind(result?.account_id);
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
  toggle.setAttribute('aria-pressed',String(show));
});
document.getElementById('cloud-alerts').onclick=()=>{location.hash='#/notifications';document.getElementById('cloud-alerts').hidden=true;};
document.getElementById('cloud-logout').onclick = () => ArgusCloud.logout('',{revoke:true});
document.getElementById('cloud-refresh').onclick = refresh;
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
const menu = document.getElementById('cloud-menu');
menu.onclick = () => menu.setAttribute('aria-expanded', String(document.body.classList.toggle('cloud-menu-open')));
document.addEventListener('click', event => {
  if (event.target.closest('.sidebar a')) {
    document.body.classList.remove('cloud-menu-open'); menu.setAttribute('aria-expanded', 'false');
  }
});
const menuIcon = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg>';
function createFeedAutoMore({getOrigin,getScroll,makeObserver,now=()=>Date.now(),visibleDocument=()=>!document.hidden}) {
  let origin='',button=null,observer=null,inView=false,armedAt=-Infinity,lastAt=-Infinity,lastY=0,touchY=null;
  function clear() {
    observer?.disconnect();observer=null;button=null;inView=false;
    origin='';armedAt=lastAt=-Infinity;lastY=0;touchY=null;
  }
  function maybeLoad() {
    const time=now(),y=getScroll();
    if(!visibleDocument()||!origin||origin!==getOrigin()||!button?.isConnected||!inView||button.disabled||button.hidden||
       button.getAttribute('data-argus-auto-more')!==origin||button.getAttribute('aria-disabled')==='true'||time-armedAt>1200||time-lastAt<600||y<lastY+64)return;
    // Consume the gesture before dispatch. Replacing a sentinel or getting
    // another observer callback does not itself page through the archive.
    armedAt=-Infinity;lastY=y;lastAt=time;
    button.click();
  }
  return {
    bind(app) {
      const current=getOrigin();
      if(current!==origin){clear();origin=current;}
      if(!origin||!makeObserver)return;
      const next=app.querySelector(origin==='dsns'?'[data-argus-auto-more="dsns"]':'[data-argus-auto-more="general"]');
      if(next===button)return;
      observer?.disconnect();observer=null;button=next;inView=false;
      if(!next)return;
      observer=makeObserver(records=>{
        if(button!==next)return;
        const record=records.find(entry=>entry.target===next);
        if(record){inView=record.isIntersecting;maybeLoad();}
      },{root:app.querySelector('.dashboard-shell__wrapper'),threshold:.25});
      observer.observe(next);
    },
    clear,
    wheel(event){if(event.isTrusted&&event.deltaY>0&&getOrigin()&&visibleDocument())armedAt=now();},
    touchStart(event){touchY=event.isTrusted&&event.touches.length===1?event.touches[0].clientY:null;},
    touchMove(event){
      if(!event.isTrusted||event.touches.length!==1){touchY=null;return;}
      const y=event.touches[0].clientY;
      if(touchY!==null&&touchY-y>=8&&getOrigin()&&visibleDocument())armedAt=now();
      touchY=y;
    },
    scroll(){maybeLoad();},
  };
}
const feedAutoMore=createFeedAutoMore({
  getOrigin:()=>ArgusCloud.authenticated?(location.hash==='#/dsns'?'dsns':onPostsRoute()?'general':''):'',
  getScroll:()=>Math.max(document.querySelector('.dashboard-shell__wrapper')?.scrollTop||0,window.scrollY||0),
  makeObserver:typeof IntersectionObserver==='function'?(callback,options)=>new IntersectionObserver(callback,options):null,
});
document.addEventListener('wheel',feedAutoMore.wheel,{passive:true});
document.addEventListener('touchstart',feedAutoMore.touchStart,{passive:true});
document.addEventListener('touchmove',feedAutoMore.touchMove,{passive:true});
document.addEventListener('scroll',feedAutoMore.scroll,{capture:true,passive:true});
function syncFeedNotice(app,header) {
  let notice=app.querySelector('.feed-sync-notice:not(.comments-sync-notice)');
  if(!header){notice?.remove();return;}
  const failure=activeSnapshot?.live_degraded;
  const previewCount=startupFeedCounts?.[location.hash==='#/dsns'?'dsns':'general']||0;
  const deferred=initialFeedPending&&!archiveDemanded&&onFeedRoute();
  const waitingForFirst=initialFeedPending&&onFeedRoute()&&(!deferred||!previewCount);
  const hasItems=Boolean(activeSnapshot?.items?.length)&&!waitingForFirst&&!startupFeedBlocked;
  const showLoad=feedLoad && (feedLoad.initial || feedLoad.total>0 || Date.now()-feedLoad.started>=2000);
  const state=showLoad || feedCatchingUp || waitingForFirst ? 'catching_up' :
    startupFeedBlocked||hasItems&&(failure||feedReadFailed) ? 'degraded' : deferred?'preview':'';
  if(!state){notice?.remove();return;}
  if(!notice){
    notice=document.createElement('div');notice.className='feed-sync-notice';
    const copy=document.createElement('div');copy.className='feed-sync-copy';
    const label=document.createElement('span');label.setAttribute('role','status');
    const details=document.createElement('small');copy.append(label,details);
    const progress=document.createElement('progress');
    const retry=document.createElement('button');retry.type='button';retry.className='btn btn--secondary';
    retry.onclick=()=>void refresh();
    const archive=document.createElement('button');archive.type='button';archive.className='btn btn--secondary';
    archive.onclick=()=>{if(!archiveDemanded){demandHistory();return;}startupFeedBlocked=false;clearStartupFeed();redraw();scheduleChrome();};
    notice.append(copy,progress,retry,archive);
  }
  if(header.nextElementSibling!==notice)header.after(notice);
  const en=document.documentElement.lang==='en';
  const loading=state==='catching_up';
  notice.classList.toggle('feed-sync-notice--background',(loading||deferred)&&Boolean(previewCount||hasItems));
  const text=state==='preview'?(en?'Showing the latest verified posts.':'Показано найсвіжіші перевірені публікації.'):loading ?
    (previewCount&&waitingForFirst
      ? feedLoad?.publisherSearch
        ? (en?'Searching verified posts and archive entries. More are loading…':'Шукаю серед перевірених дописів і записів архіву. Завантажую решту…')
        : (en?'Showing fresh verified posts. Loading the rest…':'Показано свіжі перевірені публікації. Завантажую решту…')
      : hasItems
        ? (en?'Showing verified posts. Checking for newer posts…':'Показано перевірені пости. Шукаю новіші…')
        : (en?'Loading the latest feed…':'Завантажую актуальну стрічку…')) :
    startupFeedBlocked
      ? (en?'Could not verify the full latest feed. Retry or open the archive.':'Не вдалося перевірити всю актуальну стрічку. Повторіть спробу або відкрийте архів.')
      : (en?'Latest updates are unavailable. Showing the last verified feed.':'Останні оновлення недоступні. Показано останній перевірений стан стрічки.');
  const [copy,progress,retry,archive]=notice.children;
  const [label,details]=copy.children;
  if(label.textContent!==text)label.textContent=text;
  progress.hidden=!loading;
  syncArchiveProgress(details,progress,loading?feedLoad:null,en,en?'Feed update progress':'Перебіг оновлення стрічки');
  const retryLabel=en?'Retry':'Спробувати ще';
  if(retry.textContent!==retryLabel)retry.textContent=retryLabel;
  retry.hidden=state!=='degraded';
  archive.hidden=deferred?false:!startupFeedBlocked||loading||!activeSnapshot?.items?.length;
  const archiveLabel=en?'Show verified archive':'Показати перевірений архів';
  if(archive.textContent!==archiveLabel)archive.textContent=archiveLabel;
  notice.dataset.liveReason=/^(?:(?:head_lookup|head_read|page_read)_http_[45]\d{2}|checksum|missing_head|bad_checkpoint|gap|incomplete|incomplete_page|changed|(?:head_lookup|head_read|page_read|page_invalid|sequence)_unavailable)$/.test(failure||'')?failure:'';
}
// Add section boundaries to the DOM already produced by the selected filters.
// Never reorder cards: mixed platform/date order, focus and pagination stay intact.
function syncUnreadDividers(items,visible,en) {
  const lists=new Map(), unread=new Set(visible);
  for(const card of items) {
    const list=card.parentElement;
    if(!lists.has(list))lists.set(list,[]);
    lists.get(list).push(card);
  }
  for(const [list,cards] of lists) {
    const retained=new Set();
    if(cards.some(card=>unread.has(card.dataset.argusPostId))) {
      for(let from=0;from<cards.length;) {
        const first=cards[from], fresh=unread.has(first.dataset.argusPostId);
        let to=from+1;
        while(to<cards.length && unread.has(cards[to].dataset.argusPostId)===fresh)to++;
        let divider=first.previousElementSibling;
        if(!divider?.classList.contains('feed-read-divider')) {
          divider=document.createElement('h2');divider.className='feed-read-divider';
          divider.append(document.createElement('span'),document.createElement('span'));
          first.before(divider);
        }
        retained.add(divider);
        divider.classList.toggle('feed-read-divider--new',fresh);
        const [title,count]=divider.children;
        const label=fresh?(en?'New posts':'Нові публікації'):(en?'Other posts':'Інші публікації');
        const number=fresh?String(to-from):'';
        if(title.textContent!==label)title.textContent=label;
        if(count.textContent!==number)count.textContent=number;
        if(count.hidden===fresh)count.hidden=!fresh;
        from=to;
      }
    }
    for(const divider of list.querySelectorAll(':scope > .feed-read-divider')) {
      if(!retained.has(divider))divider.remove();
    }
  }
}
function syncUnreadTools(app,header) {
  let tools=app.querySelector('.feed-read-tools');
  if(!header || !onPostsRoute() || initialFeedPending){tools?.remove();return;}
  const items=[...app.querySelectorAll('.post-list > .post-card[data-argus-post-id]')];
  const en=document.documentElement.lang==='en';
  const t=(uk,english)=>en?english:uk;
  const visible=[];
  for(const card of items){
    const id=card.dataset.argusPostId, unread=feedUnread.unread(id);
    card.classList.toggle('post-card--unread',unread);
    const existing=card.querySelector('.feed-read-card');
    if(!unread){existing?.remove();continue;}
    visible.push(id);
    const meta=card.querySelector('.post-card__meta');
    if(!meta)continue;
    let flag=existing;
    if(!flag){
      flag=document.createElement('label');flag.className='feed-read-card';
      const input=document.createElement('input');input.type='checkbox';
      const name=document.createElement('span');
      input.onchange=()=>{feedUnread.select([id],input.checked);syncChrome();};
      flag.append(input,name);meta.prepend(flag);
    }
    const title=t('Вибрати новий пост','Select new post');
    const label=t('Нове','New');
    flag.children[0].setAttribute('aria-label',title);
    flag.children[0].checked=feedUnread.selected(id);
    if(flag.children[1].textContent!==label)flag.children[1].textContent=label;
  }
  syncUnreadDividers(items,visible,en);
  const total=feedUnread.count();
  if(!items.length || (!total && !feedUnread.canUndo())){tools?.remove();return;}
  if(!tools){
    tools=document.createElement('div');tools.className='feed-read-tools';
    const status=document.createElement('span');status.setAttribute('role','status');tools.append(status);
    for(let i=0;i<4;i++){
      const button=document.createElement('button');button.type='button';button.className='btn btn--secondary';tools.append(button);
    }
  }
  const previous=header.nextElementSibling?.classList.contains('feed-sync-notice')?header.nextElementSibling:header;
  if(previous.nextElementSibling!==tools)previous.after(tools);
  const [status,choose,markSelected,markAll,undo]=tools.children;
  const selected=visible.filter(id=>feedUnread.selected(id));
  const all=visible.length>0&&selected.length===visible.length;
  const words=[
    [status,t('Непрочитані на екрані: ','Unread on screen: ')+visible.length+t(' · Усього: ',' · Total: ')+total],
    [choose,all?t('Зняти вибір','Clear selection'):t('Вибрати всі на екрані','Select all on screen')],
    [markSelected,t('Позначити вибрані прочитаними','Mark selected as read')+(selected.length?' · '+selected.length:'')],
    [markAll,t('Позначити всі прочитаними','Mark all as read')],
    [undo,t('Скасувати','Undo')]
  ];
  for(const [node,word] of words)if(node.textContent!==word)node.textContent=word;
  choose.disabled=!visible.length;markSelected.disabled=!selected.length;markAll.disabled=!total;undo.hidden=!feedUnread.canUndo();
  choose.onclick=()=>{feedUnread.select(visible,!all);syncChrome();};
  markSelected.onclick=()=>{feedUnread.mark(selected);syncChrome();};
  markAll.onclick=()=>{feedUnread.mark();syncChrome();};
  undo.onclick=()=>{feedUnread.undo();syncChrome();};
}
function syncChrome() {
  if (!ArgusCloud.authenticated) return;
  postReader.sync();
  const app = document.getElementById('app-root');
  if (!app) return;
  feedAutoMore.bind(app);
  pushPost.render(app,activeSnapshot,{loading:archivePhase==='loading'||feedCatchingUp||initialFeedPending||hydrating,en:control.preferences().language==='en'});
  const en = control.preferences().language === 'en';
  const sidebar = app.querySelector('.sidebar');
  if (sidebar) {
    let dock = sidebar.querySelector('.argus-dock');
    if (!dock) {
      dock = document.createElement('div');
      dock.className = 'argus-dock';
      const alerts = document.createElement('button');
      alerts.type = 'button';
      alerts.className = 'argus-dock__alerts';
      alerts.onclick = () => document.getElementById('cloud-alerts').click();
      dock.append(alerts);
      const user = sidebar.querySelector('.sidebar__user');
      if (user) sidebar.insertBefore(dock, user);
      else sidebar.append(dock);
    }
    dock.querySelector('.argus-dock__row')?.remove();
    const alerts = dock.querySelector('.argus-dock__alerts');
    const alertSource = document.getElementById('cloud-alerts');
    if (alerts.hidden !== alertSource.hidden) alerts.hidden = alertSource.hidden;
    if (alerts.textContent !== alertSource.textContent) alerts.textContent = alertSource.textContent;
    if (alerts.title !== alertSource.textContent) alerts.title = alertSource.textContent;
    dock.hidden = alerts.hidden;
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
  const onFeed = onFeedRoute();
  const header=onFeed?app.querySelector(location.hash==='#/dsns'?'.dsns-res-header':'.page-header'):null;
  if(reports.isMounted())reports.progress(feedLoad);
  if(location.hash==='#/analytics'){
    const view=analyticsView();
    syncViewNotice(app,view,en,!!feedLoad);
    if(!view)syncAnalyticsLoad(app,en,feedLoad,startupFeedResponse,refresh);
  }
  else syncFeedNotice(app,header);
  syncUnreadTools(app,header);
  if(header && feedRenderPending && !readingOlder() && !document.querySelector('.modal-overlay')) applyPendingFeed();
  let chip = app.querySelector('.argus-new-chip');
  if (header && (feedRenderPending || !badge.hidden)) {
    if (!chip) {
      chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'argus-new-chip';
      chip.onclick = applyPendingFeed;
    }
    const floating=feedRenderPending;
    chip.classList.toggle('argus-new-chip--floating',floating);
    const label=pendingCount
      ? (en?'New posts':'Нові публікації')+' · '+pendingCount
      : (en?'Show feed updates':'Показати оновлення стрічки');
    if(chip.textContent!==label) chip.textContent=label;
    const target=floating?app:header;
    if(chip.parentElement!==target) target.append(chip);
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
  if(pushPost.capture())scheduleChrome();
  if(ArgusCloud.authenticated){
    if((initialFeedPending||startupFeedBlocked)&&onFeedRoute())void requestStartupFeed(generation);
    else if(location.hash!=='#/archive'&&!deferArchiveHere())demandHistory();
  }
  if (location.hash === '#/archive' && ArgusCloud.authenticated) location.assign('./archive/');
  else if (booted) window.dispatchEvent(new PopStateEvent('popstate'));
});
async function restorePasswordWorkspace() {
  const current=generation;
  const resumed=await drive.resumePasswordSession();
  if (!resumed || current!==generation || ArgusCloud.authenticated) return;
  bindArchiveScope('password:'+resumed.account_id);
  if (resumed.must_change_password) {void feedCache.clear();showLoginPanel('change');return;}
  void feedCache.bind(resumed.account_id);
  try {await openAuthenticatedSession(current);}
  catch(error) {if(current===generation) ArgusCloud.logout(error.message);}
}
window.addEventListener('pagehide', () => ArgusCloud.logout('', {retainArchive:true}));
window.addEventListener('pageshow',event=>{if(event.persisted)void restorePasswordWorkspace();});
void restorePasswordWorkspace();
startRuntimePerf();
startLoginWait('boot', 'Підключення входу', drive.GSI_TIMEOUT_MS);
syncLoginButtons();
drive.prepareSignIn().then(() => {stopLoginWait('boot'); syncLoginButtons();}).catch(e => {
  stopLoginWait('boot');
  if(canUsePassword()) error.textContent = e.message + ' Можна увійти за електронною адресою та паролем.';
  else error.textContent = e.message;
  syncLoginButtons();
});
