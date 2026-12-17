import {isOfficialSocialPost} from './journal.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {workspaceReportInputs} from './reports.mjs';

const html = readFileSync(new URL('./workspace.html', import.meta.url), 'utf8');
const css = readFileSync(new URL('./workspace.css', import.meta.url), 'utf8');
const ai = readFileSync(new URL('./argus-ai.mjs', import.meta.url), 'utf8');
const workspace = readFileSync(new URL('./workspace.mjs', import.meta.url), 'utf8');

test('the cloud toolbar stays visible after sign-in', () => {
  assert.match(html, /<header id="cloud-toolbar"/);
  assert.match(html, /id="cloud-menu"[^>]*>☰<\/button>/);
  assert.match(html, /<a href="\.\/#\/">ARGUS<\/a>/);
  assert.match(html, /id="cloud-status" role="status"/);
  assert.match(html, /id="cloud-refresh">Оновити<\/button>/);
  assert.match(html, /id="cloud-logout">Вийти<\/button>/);
  assert.match(css, /#cloud-toolbar\{display:flex/);
  assert.doesNotMatch(css, /#cloud-toolbar\{display:none/);
  assert.doesNotMatch(css, /#cloud-status\{display:none/);
  assert.match(css, /#app-root>\.argus-menu-btn\{display:grid/);
  assert.match(workspace, /toolbar\.hidden = false/);
  assert.doesNotMatch(workspace, /readArchiveCache/);
});

test('ARGUS AI paints before the Drive archive resolves', () => {
  const mount = ai.slice(ai.indexOf('window.ArgusCloud.mountAi'));
  const mountCall = mount.indexOf('chat.mount(main)');
  const archiveCall = mount.indexOf('drive.readArchive');
  assert.ok(mountCall > 0);
  assert.equal(archiveCall, -1);
  assert.match(ai, /dataset\.state='loading'/);
  assert.match(ai, /dataset\.state='empty'/);
  assert.match(ai, /dataset\.state='error'/);
  assert.match(ai, /dataset\.state='ready'/);
  assert.match(workspace, /archivePhase=pendingArchive\?'loading':'ready'/);
  assert.match(workspace, /syncAiArchive\?\.\(snapshot\)/);
  assert.doesNotMatch(workspace, /analysisWarning=pendingArchive/);
});

test('login does not download maps, television, AI styles, or the WASM shell', () => {
  assert.match(html, /viewport-fit=cover/);
  assert.match(html, /manifest\.webmanifest/);
  assert.match(html, /manifest-src 'self'/);
  assert.match(html, /href="\.\/mobile\.css"/);
  assert.doesNotMatch(html, /href="\.\/maps\.css"/);
  assert.doesNotMatch(html, /href="\.\/television\.css"/);
  assert.doesNotMatch(html, /href="\.\/rag-chat\.css"/);
  assert.doesNotMatch(html, /href="\.\/control-center\.css"/);
  assert.doesNotMatch(html, /src="\.\/app\.js"/);
  assert.match(workspace, /ensureApp\(/);
  assert.match(workspace, /ensureStyles\('\.\/maps\.css'\)/);
  assert.match(workspace, /retainArchive:true/);
});

test('the assistant cannot collapse to an empty box', () => {
  assert.match(css, /#app-root \.rag-chat\{[^}]*min-height:min\(640px,calc\(100dvh - 120px\)\)/);
  assert.match(ai, /min-height:min\(640px,calc\(100dvh - 120px\)\)/);
});

test('the Graphite login shows password fields before Google regardless of service availability', () => {
  const password = html.indexOf('id="login-password"');
  const google = html.indexOf('id="login-google"');
  assert.ok(password > 0 && google > password);
  assert.match(html, /<form id="login-password" method="post">/);
  assert.doesNotMatch(html, /<fieldset id="password-fields"[^>]*disabled/);
  assert.doesNotMatch(workspace, /passwordPanel\.hidden\s*=/);
  assert.match(workspace, /passwordSubmit\.disabled = passwordSubmitting \|\| !canUsePassword\(\)/);
  assert.doesNotMatch(workspace, /probePasswordAuth|passwordFields\.disabled/);
  assert.match(html, /href="\.\/product-skin\.css"/);
  assert.match(html, /class="login-skin__globe" src="\.\/login-globe\.svg"/);
  const graphite = readFileSync(new URL('./product-skin.css', import.meta.url), 'utf8');
  assert.match(graphite, /html\.dark \.login-screen\.login-skin/);
  assert.match(graphite, /\.login-skin__brand\{color:var\(--login-text\)\}/);
  const globe = readFileSync(new URL('./login-globe.svg', import.meta.url), 'utf8');
  assert.match(globe, /including Crimea/);
  assert.match(globe, /id="ukraine-including-crimea"/);
});

test('workspace polish is scoped to existing controls and keeps motion and touch alternatives', () => {
  const graphite = readFileSync(new URL('./product-skin.css', import.meta.url), 'utf8');
  assert.match(graphite, /body\.cloud-authenticated #app-root\s*\{/);
  assert.match(graphite, /#app-root \.source-tabs__pill\{min-height:44px/);
  assert.match(graphite, /@media\(prefers-reduced-motion:reduce\)[\s\S]*post-skeleton__line/);
  assert.match(graphite, /@media\(forced-colors:active\)[\s\S]*solid Highlight/);
  assert.doesNotMatch(graphite, /\.source-tabs[^{}]*\{[^{}]*display\s*:\s*none/);
});


test('registration and reset have dedicated actions and a separate verification step',()=>{
  assert.match(html,/data-account-action="reset">Забули пароль/);
  assert.match(html,/data-account-action="register">Зареєструватися/);
  assert.match(html,/<fieldset id="account-confirm" hidden disabled>/);
  assert.match(html,/name="organization"[^>]*required/);
  assert.match(html,/autocomplete="one-time-code"/);
  assert.match(workspace,/mountAccountForm\(document, drive.accountEmailRequest\)/);
});
test('periodic comments refresh is not gated by post archive hydration',()=>{
  const refresh=workspace.slice(workspace.indexOf('async function refresh('),workspace.indexOf('async function openAuthenticatedSession'));
  assert(refresh.indexOf('comments.refresh()')>0);
  assert(refresh.indexOf('comments.refresh()')<refresh.indexOf('if(busy || hydrating) return;'));
});

test('deferred feed updates remain visible while reading and apply at the top without another archive read',async()=>{
  const {runInNewContext}=await import('node:vm');
  const helper=workspace.slice(workspace.indexOf('function applyPendingFeed()'),workspace.indexOf('window.ArgusCloud ='));
  let scroll,redraws=0,scheduled=0,older=true,onFeed=true;
  const wrapper={};
  const context={
    pendingCount:5,badge:{hidden:false},feedRenderPending:true,
    onFeedRoute:()=>onFeed,readingOlder:()=>older,
    redraw:()=>redraws++,scheduleChrome:()=>scheduled++,
    document:{querySelector:()=>wrapper,addEventListener:(event,cb,options)=>{
      assert.equal(event,'scroll');assert.equal(options.capture,true);scroll=cb;
    }},
  };
  runInNewContext(helper,context);
  scroll({target:wrapper});
  assert.equal(scheduled,0);
  assert.equal(redraws,0);
  older=false;onFeed=false;
  scroll({target:wrapper});
  assert.equal(scheduled,0);
  onFeed=true;
  scroll({target:{}});
  assert.equal(scheduled,0);
  scroll({target:wrapper});
  assert.equal(scheduled,1);
  assert.match(workspace,/if\(header && feedRenderPending && !readingOlder\(\)[^\n]+applyPendingFeed\(\)/);
  assert.match(workspace,/const target=floating\?app:header/);
  assert.match(css,/#app-root>\.argus-new-chip--floating\{position:fixed/);
  context.badge.onclick();
  assert.equal(redraws,1);
  assert.equal(context.feedRenderPending,false);
  assert.equal(context.badge.hidden,true);
  assert.equal(context.pendingCount,0);
});

test('both feeds use a verified preview without withholding other routes',async()=>{
  const {runInNewContext}=await import('node:vm');
  const gate=runInNewContext(workspace.slice(workspace.indexOf('function holdStartupPosts'),workspace.indexOf('const readingOlder'))+'\nholdStartupPosts',{URLSearchParams});
  const posts='/api/posts?limit=1000&origin=general&balance=platform';
  assert.equal(gate(posts,'#/',true),true);
  assert.equal(gate(posts,'#/feed',true),true);
  assert.equal(gate(posts,'#/analytics',true),false);
  assert.equal(gate('/api/posts?origin=dsns','#/dsns',true),true);
  assert.equal(gate('/api/posts?origin=general','#/dsns',true),false);
  assert.equal(gate('/api/posts?origin=dsns','#/analytics',true),false);
  assert.equal(gate('/api/platforms','#/',true),false);
  assert.equal(gate(posts,'#/',false),false);
  const body=workspace.slice(workspace.indexOf('async function hydrateWorkspace'),workspace.indexOf('function update(snapshot'));
  assert.ok(body.indexOf('drive.readArchive(basePromise,load.progress,(items,head,platforms)=>')<body.indexOf('const base=await basePromise'));
  assert.ok(body.includes("publishStartupFeed(items,current,'journal',head,platforms)"));
  assert.ok(workspace.includes('return createWorkspaceData({items,packages:[]},null'));
  const enter=workspace.slice(workspace.indexOf('async function enterWorkspace'),workspace.indexOf('function optionalReadError'));
  assert.ok(enter.indexOf('void requestStartupFeed(current)')>=0 && enter.indexOf('void requestStartupFeed(current)')<enter.indexOf('await ensureApp()'));
  assert.ok(enter.includes('if(!deferArchiveHere())demandHistory();'));
  assert.ok(workspace.includes('if(!archiveDemanded&&deferArchiveHere())'));
  assert.ok(workspace.includes("q.get('cursor')&&!preview?.nextCursor"));
  assert.ok(workspace.includes('drive.readRecentTail('));
  assert.match(workspace,/if\(scheduled&&!details&&onFeedRoute\(\)&&recentIndexAvailable/);
  assert.ok(body.indexOf('const snapshot=await livePromise;')<body.lastIndexOf('applyInitialArchive(snapshot)'));
  assert.ok(body.includes('initialFeedPending=false;feedCatchingUp=false;startupFeedBlocked=true;'));
  assert.ok(workspace.includes('initialFeedPending||startupFeedBlocked'));
  assert.ok(workspace.includes('startupFeedResponse?.(path)'));
  assert.ok(workspace.includes(".dsns-res-header':'.page-header"));
  assert.ok(workspace.includes('archive.hidden=deferred?false:!startupFeedBlocked||loading'));
  assert.match(css,/\.feed-sync-notice progress\{flex:0 0 100%;width:100%;/);
});

test('unread state prefers publication date, highlights real arrivals, selects, marks and restores per device account',async()=>{
  const {runInNewContext}=await import('node:vm');
  const create=runInNewContext(workspace.slice(workspace.indexOf('const unreadMax'),workspace.indexOf('const feedUnread'))+'\ncreateUnreadState',{isOfficialSocialPost});
  const db=new Map(), storage={getItem:k=>db.get(k),setItem:(k,v)=>db.set(k,v)};
  const now=Date.parse('2026-12-03T20:00:00Z'), mk=(id,stamp,origin='general')=>({id,origin,published_at:stamp,observed_at:'2026-12-03T19:00:00Z'});
  const rows=[mk('new','2026-12-03T19:00:00Z'),mk('old','2026-11-30T00:00:00Z'),mk('archive-arrival','2026-11-29T00:00:00Z'),mk('dsns','2026-12-03T19:00:00Z','dsns')];
  let a=create(()=>storage,()=>now);
  const profile={provider:'password',displayName:'Franchuk'};
  a.bind(profile);a.observe(rows,[rows[2]]);
  assert.equal(a.count(),2);assert.equal(a.unread('old'),false);assert.equal(a.unread('dsns'),false);
  a.select(['new','old'],true);
  assert.equal(a.selected('new'),true);assert.equal(a.selected('old'),false);
  assert.equal(a.mark(['new']),1);assert.equal(a.selected('new'),false);assert.equal(a.count(),1);
  a.undo();assert.equal(a.count(),2);assert.equal(a.mark(),2);assert.equal(a.count(),0);
  a=create(()=>storage,()=>now);a.bind(profile);a.observe(rows,[rows[2]]);assert.equal(a.count(),0);
  a.bind({provider:'password',displayName:'Different'});assert.equal(a.count(),2);
  const official=['facebook','instagram','tiktok','vk','x'].map(platform=>({...rows[3],id:'official-'+platform,platform}));
  a.observe([...rows,...official]);
  for(const row of official)assert.equal(a.unread(row.id),true);
  assert.equal(a.unread('dsns'),false);
  const old={...official[0],published_at:rows[1].published_at};
  a.observe([old],[old]);assert.equal(a.unread(old.id),true);
  assert.ok([...db.values()].every(v=>!v.includes('2026')));
});

test('inline unread boundaries follow visible sort and filters without moving cards, duplicates or stale labels', async()=>{
  const {runInNewContext}=await import('node:vm');
  const refresh=runInNewContext(workspace.slice(workspace.indexOf('function syncUnreadDividers'),workspace.indexOf('function syncUnreadTools'))+'\nsyncUnreadDividers',{
    document:{createElement:tag=>new Element(tag)},
  });
  class Element {
    constructor(tag,id){this.tag=tag;this.dataset={argusPostId:id};this.children=[];this.className='';this.textContent='';this.hidden=false;
      this.classList={
        contains:key=>this.className.split(' ').includes(key),
        toggle:(key,on)=>{const classes=new Set(this.className.split(' '));if(on)classes.add(key);else classes.delete(key);this.className=[...classes].join(' ');},
      };
    }
    append(...items){for(const item of items){this.children.push(item);item.parentElement=this;}}
    before(item){const list=this.parentElement;list.children.splice(list.children.indexOf(this),0,item);item.parentElement=list;}
    remove(){const list=this.parentElement;list.children.splice(list.children.indexOf(this),1);this.parentElement=null;}
    get previousElementSibling(){const nodes=this.parentElement.children;return nodes[nodes.indexOf(this)-1]||null;}
    querySelectorAll(){return this.children.filter(e=>e.classList.contains('feed-read-divider'));}
  }
  const list=new Element('div');
  const posts=['other','unread-1','unread-2','seen','unread-3'].map(id=>new Element('article',id));
  const structure=()=>list.children.map(e=>e.tag==='article'?e.dataset.argusPostId:e.children.map(x=>x.hidden?'':x.textContent).filter(Boolean).join(':'));
  list.append(...posts);
  refresh(posts,['unread-1','unread-2','unread-3','filtered-away'],false);
  assert.deepEqual(structure(),[
    'Інші публікації','other','Нові публікації:2','unread-1','unread-2','Інші публікації','seen','Нові публікації:1','unread-3',
  ]);
  const unchanged=[...list.children];
  refresh(posts,['unread-1','unread-2','unread-3','filtered-away'],false);
  assert.deepEqual(list.children,unchanged);
  refresh(posts,['unread-2'],true);
  assert.deepEqual(structure(),['Other posts','other','unread-1','New posts:1','unread-2','Other posts','seen','unread-3']);
  refresh(posts,['filtered-away'],false);
  assert.deepEqual(list.children,posts);
  assert.match(workspace,/if\(!header \|\| !onPostsRoute\(\) \|\| initialFeedPending\)/);
  assert.match(css,/html\.dark #app-root \.feed-read-divider--new/);
});

test('cabinet generates a report from the authenticated archive independently of feed loading', async () => {
  assert.match(workspace,/createReportsController\(workspaceReportInputs\(drive,/);
  const snapshot={snapshot_sha256:'a'.repeat(64),items:[{id:'test:1'}]}, analysis={assessments:{}};
  let denied=null;
  const drive={
    async readArchive(...args) {assert.deepEqual(args,[]);return snapshot;},
    async readAnalysis(s) {assert.equal(s,snapshot);return analysis;}
  };
  const load=workspaceReportInputs(drive,e=>{denied=e;});
  assert.deepEqual(await load(),{snapshot,analysis});
  drive.readAnalysis=async()=>{throw Object.assign(new Error('unavailable'),{status:503});};
  assert.match((await load()).warning,/Оцінки недоступні/);
  const sessionInputs={snapshot,analysis};
  assert.deepEqual(await load(()=>sessionInputs),sessionInputs);
  const newScores={updated_at:'now',assessments:{}};
  drive.readAnalysis=async received=>{assert.equal(received,snapshot);return newScores;};
  assert.deepEqual(await load(()=>sessionInputs,true),{snapshot,analysis:newScores});
  let archiveCalls=0;
  const offline=new Error('Drive timeout');
  const fallback=workspaceReportInputs({
    async readArchive(){archiveCalls++;throw offline;},
    async readRecentFeed(){throw offline;}
  },()=>assert.fail('ordinary timeout ended the session'),async()=>({items:snapshot.items}));
  const partial=await fallback();
  assert.equal(partial.snapshot.partial,true);
  assert.deepEqual(partial.snapshot.items,snapshot.items);
  assert.equal(partial.analysis,null);assert.equal(archiveCalls,0);
  const expired=Object.assign(new Error('expired'),{status:401});
  drive.readAnalysis=async()=>{throw expired;};
  await assert.rejects(load,e=>e===expired);
  assert.equal(denied,expired);
  denied=null;
  drive.readArchive=async()=>{throw expired;};
  await assert.rejects(load,e=>e===expired);
  assert.equal(denied,expired);
});

test('Generate waits for the complete archive even when a feed uses a different ID and the full read is slow',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  let finish, scored;
  const full={items:[{id:'canonical',identity_aliases:['preview']},{id:'other-platform'}]};
  const reading=new Promise(resolve=>{finish=resolve;});
  const load=workspaceReportInputs({readArchive:()=>reading,readAnalysis:async s=>{scored=s;return null;}},()=>{});
  const result=load(()=>({snapshot:{items:[{id:'preview'}],partial:true}}),true);
  t.mock.timers.tick(8000);
  assert.equal(scored,undefined);
  finish(full);
  assert.equal((await result).snapshot,full);
  assert.equal(scored,full);
});

test('report scores include unique hot and platform rows only for the same journal head',async()=>{
  const initial={id:'first'}, extra={id:'extra'}, lane={id:'lane'};
  const recent={items:[initial],head:{sha:'same'}};
  let hotHead='same';
  const tailOnly={id:'journal-only'};
  let scored;
  const load=workspaceReportInputs({
    readArchive:async()=>null,
    readRecentTail:async()=>({head:{sha:hotHead},entries:[{row:tailOnly}]}),
    readHotFeed:async()=>({head:{sha:hotHead},items:[initial,extra],byPlatform:new Map([['rss',[extra,lane]]])}),
    readAnalysis:async snapshot=>{scored=snapshot;return null;},
  },()=>assert.fail('unexpected logout'),async()=>recent);
  const result=await load(()=>({}),true);
  assert.equal(result.snapshot,scored);
  assert.equal(scored.partial,true);
  assert.deepEqual(scored.items,[initial,extra,lane,tailOnly]);
  hotHead='older';
  assert.deepEqual((await load(()=>({}),true)).snapshot.items,[initial]);
});

test('Notifications is a first-class cloud sidebar route and stays compact on phones',()=>{
  const sidebar=readFileSync(new URL('../src/layout/Sidebar.cpp',import.meta.url),'utf8');
  const router=readFileSync(new URL('../src/main.cpp',import.meta.url),'utf8');
  const controls=readFileSync(new URL('./control-center.css',import.meta.url),'utf8');
  assert.match(sidebar, /\{"Сповіщення", routes::kNotifications, "bell", false\}/);
  assert.match(sidebar, /if \(active\) dom::setAttr\(row, "aria-current", "page"\)/);
  assert.match(sidebar, /if \(!deployment::cloud && item\.path == routes::kNotifications\) continue/);
  assert.match(router, /\{"settings", "personalization", "profile", "help", "notifications"\}/);
  assert.match(controls, /notifications \.control-grid\s*\{\s*grid-template-columns:repeat\(2,minmax\(0,1fr\)\)/);
  assert.match(controls, /@media \(max-width:560px\)\s*\{\s*\.control-center--notifications \.control-grid\s*\{\s*grid-template-columns:minmax\(0,1fr\)/);
  assert.match(controls, /\.control-center--notifications \.settings-card\s*\{[\s\S]*?background:var\(--graphite-raised,var\(--bg-surface\)\)/);
});

test('home skeleton clears when the general feed-only preview is verified',async()=>{
  const {runInNewContext}=await import('node:vm');
  const start=workspace.indexOf('  archiveSnapshot() {');
  const end=workspace.indexOf('\n  logout(',start);
  const context={location:{hash:'#/'},initialFeedPending:true,onPostsRoute:()=>true,startupFeedCounts:null,activeSnapshot:{items:[]},archivePhase:'loading',archiveError:''};
  const archiveSnapshot=runInNewContext('({'+workspace.slice(start,end)+'}).archiveSnapshot',context);
  assert.equal(archiveSnapshot().phase,'loading');
  context.startupFeedCounts={general:0,dsns:4};
  assert.equal(archiveSnapshot().phase,'loading');
  context.startupFeedCounts={general:2,dsns:0};
  assert.equal(archiveSnapshot().phase,'ready');
  context.onPostsRoute=()=>false;
  assert.equal(archiveSnapshot().phase,'loading');
  context.initialFeedPending=false;
  context.archivePhase='error';
  assert.equal(archiveSnapshot().phase,'error');
});

test('Sidebar Analytics starts one LIVE read, redraws an unchanged base, and recovers from a failed replay',async()=>{
  const {runInNewContext}=await import('node:vm');
  const section=(start,end)=>workspace.slice(workspace.indexOf(start),workspace.indexOf(end,workspace.indexOf(start)));
  const base={items:[{id:'old'}],live_checkpoint:{last:1,sha:'a'.repeat(64)}};
  const overlay={...base,items:[...base.items,{id:'new'}],liveSequence:2,live_sha256:'b'.repeat(64)};
  const failed={...base,live_degraded:'page_read_http_503'};
  for(const result of [base,overlay,failed,{...overlay,live_degraded:'gap'},new Error('offline')]){
    let release,applied,replay,reads=0;
    const pending=new Promise(resolve=>{release=resolve;});
    const loaded=new Promise(resolve=>{applied=resolve;});
    const draws=[];
    const context={
      location:{hash:'#/'},generation:1,initialFeedPending:true,archiveDemanded:false,
      activeSnapshot:{items:[]},archivePhase:'loading',archiveError:'',currentAnalysis:null,
      hydrating:false,busy:false,analysisPending:false,lastDetails:Date.now(),status:{},
      onFeedRoute:()=>false,onPostsRoute:()=>false,holdStartupPosts:()=>false,
      drive:{readVerifiedBase:async()=>base,readArchive:async()=>{reads++;await pending;if(result instanceof Error)throw result;return result;}},
      reports:{update(){}},feedUnread:{observe(){}},startFeedLoad:()=>({finish(){}}),
      refreshAnalysis:async()=>{},clearStartupFeed(){},scheduleChrome(){},update:()=>applied(),
      redraw:()=>draws.push(context.ArgusCloud.archiveSnapshot().phase),
      response:()=>JSON.stringify({status:200,body:{totalPosts:0}}),
    };
    const {refresh,hydrate}=runInNewContext([
      'globalThis.ArgusCloud={authenticated:true,keywords:{refresh(){}},',
      section('  response(path) {','  logout('),'};',
      section('function demandHistory()', 'const recentStartup='),
      section('function applyInitialArchive(','function clearStartupFeed('),
      section('async function hydrateWorkspace(','function update(snapshot'),
      section('async function refresh({scheduled','async function openAuthenticatedSession('),
      '({refresh,hydrate:hydrateWorkspace})',
    ].join('\n'),context);
    const summary=()=>JSON.parse(context.ArgusCloud.response('/api/analytics/summary?origin=general&from=2026-12-10'));
    // Simulate Router.navigate's pushState, without an intervening hashchange.
    context.hydrateWorkspace=current=>replay=hydrate(current);
    context.location.hash='#/analytics';
    assert.equal(summary().status,503);
    assert.equal(context.archiveDemanded,true);
    assert.equal(summary().status,503);
    await refresh({scheduled:true});
    assert.equal(reads,1);
    await loaded;
    assert.equal(context.activeSnapshot,base);
    assert.deepEqual(draws,['loading']);
    assert.equal(summary().status,503);
    context.location.hash='#/reports';
    assert.equal(context.ArgusCloud.archiveSnapshot().phase,'ready');
    assert.equal(summary().status,200);
    context.location.hash='#/analytics';
    release();
    await replay;
    assert.equal(context.initialFeedPending,false);
    const error=result===failed || result instanceof Error;
    assert.deepEqual(draws,['loading',error?'error':'ready']);
    assert.equal(summary().status,error?503:200);
    if(result instanceof Error || result===base){
      context.drive.readArchive=async()=>{throw new Error('read failed');};
      await refresh();
      assert.equal(draws.at(-1),'error');
      assert.equal(summary().status,503);
      context.drive.readArchive=async()=>base;
      await refresh();
      assert.equal(draws.at(-1),'ready');
      assert.equal(summary().status,200);
    }
  }
});

test('global feed notice removal cannot remove the loader owned by Comments',async()=>{
  const {runInNewContext}=await import('node:vm');
  const start=workspace.indexOf('function syncFeedNotice(');
  const end=workspace.indexOf('function syncChrome(',start);
  const sync=runInNewContext(workspace.slice(start,end)+'\nsyncFeedNotice');
  const removed=[];
  const comments={remove:()=>removed.push('comments')};
  const feed={remove:()=>removed.push('feed')};
  const app={querySelector:selector=>selector==='.feed-sync-notice'?comments:
    selector==='.feed-sync-notice:not(.comments-sync-notice)'?feed:null};
  sync(app,null);
  assert.deepEqual(removed,['feed']);
});

test('automatic paging consumes one trusted downward scroll on the current route and honors control state',async()=>{
  assert.match(workspace,/function syncChrome\(\)[\s\S]*?feedAutoMore\.bind\(app\);/);
  const {runInNewContext}=await import('node:vm');
  const start=workspace.indexOf('function createFeedAutoMore(');
  const end=workspace.indexOf('const feedAutoMore=',start);
  const create=runInNewContext(workspace.slice(start,end)+'\ncreateFeedAutoMore');
  let origin='general',y=0,time=0,clicks=0,callback,oldCallback,disconnects=0;
  const make=id=>({isConnected:true,disabled:false,hidden:false,getAttribute:key=>key==='data-argus-auto-more'?id:null,click:()=>clicks++});
  let general=make('general'),dsns=make('dsns');
  const app={querySelector:selector=>selector.includes('"general"')?general:selector.includes('"dsns"')?dsns:null};
  const auto=create({getOrigin:()=>origin,getScroll:()=>y,now:()=>time,visibleDocument:()=>true,
    makeObserver(cb){callback=cb;return {observe(){},disconnect(){disconnects++;}};}});
  auto.bind(app);
  y=100;callback([{target:general,isIntersecting:true}]);assert.equal(clicks,0);
  auto.wheel({isTrusted:false,deltaY:10});auto.scroll();assert.equal(clicks,0);
  auto.wheel({isTrusted:true,deltaY:10});auto.scroll();assert.equal(clicks,1);
  time=100;oldCallback=callback;const old=general;general=make('general');auto.bind(app);
  callback([{target:general,isIntersecting:true}]);assert.equal(clicks,1);
  oldCallback([{target:old,isIntersecting:true}]);assert.equal(clicks,1);
  time=900;y=120;auto.wheel({isTrusted:true,deltaY:10});auto.scroll();assert.equal(clicks,1);
  y=170;general.disabled=true;auto.scroll();assert.equal(clicks,1);
  general.disabled=false;auto.scroll();assert.equal(clicks,2);
  origin='dsns';auto.bind(app);callback([{target:dsns,isIntersecting:true}]);assert.equal(clicks,2);
  origin='';auto.wheel({isTrusted:true,deltaY:50});auto.scroll();assert.equal(clicks,2);
  auto.clear();assert.ok(disconnects>=3);
});

test('open feed polls the live journal independently of its unchanged index and ignores a previous session',async()=>{
  const {runInNewContext}=await import('node:vm');
  const poll=workspace.slice(workspace.indexOf('let liveWindow='),workspace.indexOf('function demandHistory()'));
  const request=workspace.slice(workspace.indexOf('async function requestStartupFeed'),workspace.indexOf('async function hydrateWorkspace'));
  const first={},second={};
  let time=1,head=first,reads=0;
  const renders=[];
  const context={generation:1,initialFeedPending:true,startupFeedBlocked:false,archiveDemanded:false,
    onFeedRoute:()=>true,requestSelectedPlatform(){},startupSelectedPlatform:'',ArgusCloud:{authenticated:true},
    Date:{now:()=>time},drive:{async readRecentTail(){reads++;return head;}},
    recentStartup:{async tryRead(){return null;}},refreshStartupView(){renders.push(context.windowState());}};
  const session=runInNewContext(poll+request+'\n({tick:()=>requestStartupFeed(generation),settle:()=>startupTailFlight,state:()=>liveWindow})',context);
  context.windowState=session.state;
  await session.tick();await session.settle();
  time=1000;head=second;await session.tick();assert.equal(reads,1);
  time=30001;await session.tick();await session.settle();
  assert.deepEqual(renders,[first,second]);
  time+=30000;await session.tick();await session.settle();
  assert.deepEqual(renders,[first,second]);
  let release;
  time+=30000;context.drive.readRecentTail=()=>new Promise(resolve=>{release=resolve;});
  await session.tick();context.generation++;release({});await session.settle();
  assert.deepEqual(renders,[first,second]);
  const home=readFileSync(new URL('../src/pages/HomePage.cpp',import.meta.url),'utf8');
  assert.match(home,/pagination=cursor&limit=50&origin=all/);
});

test('a slow archive replay keeps polling the visible platform without overlapping or publishing late rows',async()=>{
  const {runInNewContext}=await import('node:vm');
  const poll=workspace.slice(workspace.indexOf('let liveWindow='),workspace.indexOf('function demandHistory()'));
  const reads=[],renders=[];
  let time=0,release,visible=true;
  const context={generation:7,initialFeedPending:true,startupFeedBlocked:false,archiveDemanded:true,
    onFeedRoute:()=>visible,Date:{now:()=>time},refreshStartupView:()=>renders.push(session.state()),
    drive:{readRecentTail:previous=>{reads.push(previous);return new Promise(resolve=>{release=resolve;});}}};
  const session=runInNewContext(poll+'\n({tick:()=>requestBoundedTail(generation),settle:()=>startupTailFlight,state:()=>liveWindow})',context);
  const first={entries:[{row:{platform:'yandex',id:'article'}}]};
  session.tick();time=61000;session.tick();assert.deepEqual(reads,[null]);
  release(first);await session.settle();assert.deepEqual(renders,[first]);
  time+=59000;session.tick();assert.equal(reads.length,1);
  time+=1000;visible=false;session.tick();assert.equal(reads.length,1);
  visible=true;session.tick();assert.deepEqual(reads,[null,first]);
  context.initialFeedPending=false;release({entries:[]});await session.settle();
  assert.deepEqual(renders,[first]);assert.equal(session.state(),first);
});

test('stalled full replay returns a compact partial draft and a later retry can complete',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const compact={items:[{id:'compact',identity_aliases:['feed-id']}]}, full={items:[...compact.items,{id:'another'}]};
  const recent={id:'feed-id',text:'complete fixture row'};
  const drive={readArchive:()=>new Promise(()=>{}),readVerifiedBase:async()=>compact,readRecentFeed:async()=>({items:[recent]}),readAnalysis:async()=>null};
  const load=workspaceReportInputs(drive,()=>assert.fail('unexpected logout'));
  const first=load(()=>({}),true);
  t.mock.timers.tick(45000);
  const partial=await first;
  assert.equal(partial.snapshot.partial,true);
  assert.deepEqual(partial.snapshot.items,[recent]);
  drive.readArchive=async()=>full;
  assert.equal((await load(()=>({}),true)).snapshot,full);
});
test('score deadline preserves results already verified against this snapshot',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  let started;
  const ready=new Promise(resolve=>{started=resolve;});
  const verified={assessments:{one:{status:'completed'}}}, snapshot={items:[{id:'one'}]};
  const load=workspaceReportInputs({readArchive:async()=>snapshot,readAnalysis:(_,{onVerified})=>{
    onVerified(verified);started();return new Promise(()=>{});
  }},()=>{});
  const result=load(()=>({}),true);
  await ready;
  t.mock.timers.tick(30000);
  assert.equal((await result).analysis,verified);
});

test('the same replay upgrades a bounded partial result when it finishes without a retry',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  let release,reads=0,active=true;
  const full={items:[{id:'one'},{id:'two'}]},score={assessments:{}};
  const replay=new Promise(resolve=>{release=resolve;});
  const drive={readArchive:()=>{reads++;return replay;},readAnalysis:async()=>score};
  const load=workspaceReportInputs(drive,()=>assert.fail('unexpected logout'));
  const first=load(()=>active?{}:null,true);
  t.mock.timers.tick(45000);
  const partial=await first;
  assert.equal(partial.snapshot.partial,true);
  const completion=partial.completeArchive();
  release(full);
  assert.deepEqual(await completion,{snapshot:full,analysis:score});
  assert.equal(reads,1);
  active=false;
  assert.equal(await partial.completeArchive(),null);
});

test('reports retry a transient degraded Drive read once, leaving integrity and permission failures alone',async()=>{
  const rows=[{id:'verified'}],full={items:rows};
  for(const [reason,recover,expectedReads] of [
    ['page_read_http_503',true,2],['head_lookup_http_429',false,2],['checksum',false,1],['page_read_http_403',false,1]
  ]){
    const partial={items:rows,live_degraded:reason};
    let reads=0;
    const load=workspaceReportInputs({
      readArchive:async()=>++reads===2 && recover?full:partial,readAnalysis:async()=>null,
    },()=>{});
    const result=await load(()=>({}),true);
    assert.equal(reads,expectedReads);
    if(recover)assert.equal(result.snapshot,full);
    else assert.equal(result.snapshot.partial,true);
  }
});

test('DSNS resources omit RuTube before pagination and export while the main feed retains it',async()=>{
  const page=readFileSync(new URL('../src/pages/DsnsResourcesPage.cpp',import.meta.url),'utf8');
  assert.doesNotMatch(page.slice(page.indexOf('kPlatforms ='),page.indexOf('const PlatformMeta &platformMeta')),/rutube/i);
  assert.ok(page.includes('/api/posts?pagination=cursor&limit=50&origin=dsns&view=resources'));
  assert.ok(page.includes('/api/posts?origin=dsns&view=resources'));
  const {createWorkspaceData}=await import('./workspace-data.mjs');
  const post=(platform,origin='dsns')=>({id:platform+':'+origin,platform,origin,source_id:'s',
    files:[],text:'Test',published_at:'2026-12-01T12:00:00Z'});
  const read=createWorkspaceData({items:[post('telegram'),post('rutube'),post('youtube'),post('rutube','general')]});
  const body=path=>JSON.parse(read(path)).body;
  const resources='/api/posts?origin=dsns&view=resources';
  const url=resources+'&pagination=cursor&limit=1';
  const first=body(url);
  assert.equal(first.totalMatched,2);
  assert.ok(first.nextCursor);
  const second=body(url+'&cursor='+encodeURIComponent(first.nextCursor));
  assert.equal(second.nextCursor,null);
  const names=rows=>rows.map(p=>p.platform).sort();
  assert.deepEqual(names([...first.posts,...second.posts]),['telegram','youtube']);
  assert.deepEqual(names(body(resources).posts),['telegram','youtube']);
  assert.deepEqual(body(resources+'&platform=rutube').posts,[]);
  assert.equal(body('/api/posts?origin=dsns&platform=rutube').posts.length,1);
  assert.equal(body('/api/posts?origin=all&platform=rutube&pagination=cursor').totalMatched,2);
  assert.ok(body('/api/platforms').platforms.some(p=>p.id==='rutube'));
  assert.equal(body('/api/analytics/summary?origin=dsns').totalPosts,3);
});

test('Analytics previews deduplicate posts, respect origin and never present a missing slice as zero',async()=>{
  const {previewSummary}=await import('./analytics-preview.mjs');
  const {createWorkspaceData}=await import('./workspace-data.mjs');
  const post={id:'sample:1',platform:'rss',origin:'general',source_id:'a',files:[],text:'text'};
  const read=createWorkspaceData({items:[post,post,{...post,id:'sample:2',origin:'unknown',views:4},
    {...post,id:'sample:3',origin:'dsns',views:12},{...post,id:'sample:4',sample:true}]});
  assert.equal(previewSummary(null,'general'),null);
  assert.equal(previewSummary(read,'general').totalPosts,2);
  assert.equal(previewSummary(read,'general').totalViews,4);
  assert.equal(previewSummary(read,'general').metricCoverage.views.knownPosts,1);
  assert.equal(previewSummary(read,'dsns').totalPosts,1);
  assert.equal(previewSummary(read,'dsns').totalViews,12);
  assert.equal(previewSummary(read,'general').totalInteractions,null);
  assert.equal(previewSummary(createWorkspaceData({items:[post]}),'dsns'),null);
  assert.equal(previewSummary(read,'all'),null);
});

test('Analytics progress uses only newly verified changes for the retry estimate',async()=>{
  const {syncArchiveProgress}=await import('./analytics-preview.mjs');
  const details={},bar={setAttribute(){},removeAttribute(k){delete this[k];}};
  const load={started:Date.now()-10000,offset:400,pages:20,verified:400,total:900};
  syncArchiveProgress(details,bar,load,false,'progress');
  assert.equal(bar.max,900);
  assert.equal(bar.value,400);
  assert.doesNotMatch(details.textContent,/приблизно/);
  load.verified=500;
  syncArchiveProgress(details,bar,load,false,'progress');
  assert.match(details.textContent,/Перевірено змін: 500 \/ 900/);
  assert.match(details.textContent,/Ще приблизно 4[05] с/);
  load.verified=900;
  syncArchiveProgress(details,bar,load,false,'progress');
  assert.equal(bar.value,undefined);
  assert.match(details.textContent,/Застосовую оновлення/);
});

test('Analytics shows the fast view first and requests originals once for full tone coverage',async()=>{
  const {runInNewContext}=await import('node:vm');
  const view={snapshot:{projection:true,liveSequence:42},scores:{}};
  const snapshot={liveSequence:42},queue=[];
  let reads=0;
  const state={ArgusCloud:{authenticated:true},activeSnapshot:snapshot,analyticsReader:{current:()=>view,refresh(){}},
    onAnalytics:()=>state.visible,initialFeedPending:true,startupFeedBlocked:false,archiveDemanded:false,generation:1,
    visible:false,archivePhase:'loading',startupFeedItems:null,setTimeout:f=>queue.push(f),tonePending:null,
    analysisPending:false,hydrating:false,currentAnalysis:null,usingArchiveTone:false,analyticsRecovery:null,
    demandHistory(){state.archiveDemanded=true;reads++;}};
  const {primeAnalytics,analyticsView}=runInNewContext(
    workspace.slice(workspace.indexOf('function analyticsView()'),workspace.indexOf('function holdStartupPosts('))+
    '\n({primeAnalytics,analyticsView})',state);
  primeAnalytics();assert.equal(queue.length,0);
  state.visible=true;primeAnalytics();state.generation++;
  queue.shift()();assert.equal(reads,0);
  primeAnalytics();primeAnalytics();
  assert.equal(analyticsView(),view);assert.equal(reads,0);
  for(const fn of queue)fn();
  assert.equal(reads,1);
  state.initialFeedPending=false;state.archivePhase='ready';state.tonePending=snapshot;
  assert.equal(analyticsView(),view);
  state.tonePending=null;state.analysisPending=true;
  assert.equal(analyticsView(),view);
  state.analysisPending=false;
  assert.equal(analyticsView(),null);
  state.tonePending=state.activeSnapshot={liveSequence:43};
  assert.equal(analyticsView(),null);
});

test('archive handoff rechecks only missing TypeSafe rows and keeps recovered ratings in Analytics',async()=>{
  const [{runInNewContext},{createHash},{createWorkspaceData},analysis]=await Promise.all([
    import('node:vm'),import('node:crypto'),import('./workspace-data.mjs'),import('./analysis.mjs')]);
  const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
  const row=id=>({id,platform:'rss',origin:'general',published_at:'2026-11-02T12:00:00Z',text:'Пожежа'});
  const score=(id,value)=>({version:'argus-dsns-v1',status:'completed',content_sha256:analysis.rowChecksum(row(id),hash),
    assessments:{sentiment:{value},critical:{value:true}}});
  const snapshot_sha256='a'.repeat(64),live_sha256='b'.repeat(64);
  const snapshot={snapshot_sha256,live_checkpoint:{last:14,sha:live_sha256},
    items:[row('valid'),row('fresh'),row('removed'),{...row('edited'),text:'Змінено'}]};
  const scores={snapshot_sha256,assessments:Object.fromEntries(snapshot.items.map(({id})=>[id,score(id,'positive')]))};
  const view={snapshot:{projection:true,liveSequence:14,live_sha256,snapshot_sha256},scores};
  const partial={snapshot_sha256,incomplete:true,assessments:{fresh:score('fresh','negative'),removed:null}};
  const section=(start,end)=>workspace.slice(workspace.indexOf(start),workspace.indexOf(end,workspace.indexOf(start)));
  const code=section('function analyticsView()','function primeAnalytics(')+
    section('function update(snapshot','let analysisWarning=')+
    section('async function recoverAnalyticsScores(','async function refresh({scheduled')+
    '\n({refreshAnalysis,analyticsView,recoverAnalyticsScores,update})';
  const state={...analysis,createWorkspaceData,generation:1,activeSnapshot:snapshot,analyticsRecovery:null,
    currentAnalysis:null,analysisWarning:'',publishedAnalytics:null,pendingCritical:new Map([['valid',{}]]),
    ArgusCloud:{authenticated:true},analyticsReader:{current:()=>state.view},view,usingArchiveTone:false,
    archivePhase:'ready',initialFeedPending:false,feedCatchingUp:false,startupFeedBlocked:false,
    analysisPending:false,hydrating:false,tonePending:null,warmedSnapshot:snapshot,booted:false,
    control:{preferences:()=>({}),observePosts:()=>assert.fail('unexpected alert')},sources:[],
    reports:{update:(_,scores)=>{state.reportScores=scores;}},lastCompletePostRead:1,ragChat:null,
    status:{},scheduleChrome(){},onAnalytics:()=>true,drive:{readPublishedAnalytics:async()=>null,
      readAnalysis:async()=>partial,checksum:bytes=>{state.checks++;return hash(bytes);}},checks:0};
  const {refreshAnalysis,analyticsView,recoverAnalyticsScores,update}=runInNewContext(code,state);
  const summary=()=>JSON.parse(state.response('/api/analytics/summary?origin=general')).body;
  const refresh=async()=>{await refreshAnalysis(snapshot,1);await new Promise(resolve=>setImmediate(resolve));};
  await refresh();
  assert.equal(state.checks,2);
  assert.equal(analyticsView(),null);
  assert.deepEqual(summary().sentiment,{positive:1,negative:1,neutral:0});
  assert.equal(summary().postTone.estimated,4);
  assert.equal(state.reportScores,partial);assert.equal(state.currentAnalysis,partial);
  assert.equal(partial.assessments.removed,null);assert.equal(partial.assessments.valid,undefined);
  assert.equal(JSON.parse(state.response('/api/posts')).body.posts.find(p=>p.id==='valid').mentionTone,'');
  update(snapshot,partial);
  assert.equal(summary().ai.assessed,2);
  state.drive.readAnalysis=async()=>null;
  await refresh();
  assert.equal(summary().ai.assessed,0);
  assert.equal(state.analyticsRecovery,null);

  state.drive.readAnalysis=async()=>{throw new Error('offline');};
  for(const unsafe of [{...view,loading:true},{...view,stale:true},{...view,scoreError:true},
      {...view,snapshot:{...view.snapshot,liveSequence:15}},{...view,snapshot:{...view.snapshot,live_sha256:'f'.repeat(64)}}]){
    state.view=unsafe;
    await refresh();
    assert.equal(summary().ai.assessed,0);assert.equal(state.checks,2);
  }
  state.view=view;
  state.usingArchiveTone=false;
  const late=recoverAnalyticsScores();
  assert.equal(analyticsView(),view);
  await late;
  assert.equal(analyticsView(),null);
  assert.equal(summary().ai.assessed,3);
  state.drive.readAnalysis=async()=>{throw Object.assign(new Error('denied'),{status:403});};
  await assert.rejects(refresh(),{status:403});
  assert.equal(summary().ai.assessed,0);
  await recoverAnalyticsScores();
  assert.equal(summary().ai.assessed,0);
  state.drive.readAnalysis=async()=>partial;
  state.drive.checksum=bytes=>{state.view=null;return hash(bytes);};
  await refresh();
  assert.equal(summary().ai.assessed,1);
});
