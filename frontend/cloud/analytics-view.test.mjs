import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {gzipSync} from 'node:zlib';
import {decodeAnalyticsView,decodeAnalyticsParts,projectedRow,validateViewPointer} from './analytics-view.mjs';
import {createAnalyticsReader} from './analytics-reader.mjs';
import {analysisForArchive,unchangedScores} from './analysis.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
const generated_at=new Date().toISOString();
const base={format:'argus-analytics-view-v1',base_sha256:'a'.repeat(64),live_sequence:800000,live_sha256:'b'.repeat(64),generated_at};
const fields=['general:1','rss','general','s','Медіа','','Київ','media','2026-11-01T22:30:00Z',
  '2026-11-02T01:30:00Z',[],5,1,2,'','',hash('raw'),hash('stable'),'positive',false];
const official=['dsns:2','vk','dsns','unit','ДСНС','','','','2026-11-02T01:00:00Z',
  '2026-11-02T01:30:00Z',[],null,4,0,'','Публікація',hash('unit'),hash('unit stable'),null,false];
function make(rows=[fields,official],metadata={}){
  const doc={...base,...metadata};
  const bytes=gzipSync(JSON.stringify({...doc,rows}));
  const p={...doc,slot:0,id:'analytics_1234',sha256:hash(bytes),rows:rows.length};
  return {bytes,p,decode:()=>decodeAnalyticsView(p,bytes,hash)};
}
const summary=(read,filter='origin=general&includeUnmarked=1')=>JSON.parse(read('/api/analytics/summary?'+filter)).body;
const scored={status:'completed',version:'argus-dsns-v1',content_sha256:fields[16],
  assessments:{sentiment:{value:'negative'},topic:{value:'fire'}}};
const analysis={assessments:{[fields[0]]:scored},snapshot_sha256:base.base_sha256};
test('projection deduplicates aliases and preserves exact local tone, source dimensions and independent verified scores',async()=>{
  const older=fields.slice();older[0]='copy';older[10]=[fields[0]];older[9]='2026-10-01T00:00:00Z';older[11]=900;
  const legacy=fields.slice();legacy[0]='legacy';legacy[2]='unknown';legacy[8]='';legacy[11]=null;
  const snap=await make([fields,older,legacy,official]).decode();
  const scores=await analysisForArchive(analysis,snap,hash);
  const read=createWorkspaceData(snap,scores,[{id:'unit',platform:'vk',origin:'dsns',category:'regional',references:[{sheet:'ДСНС ресурси',cell:'C158'}]}]);
  const all=summary(read);
  assert.equal(all.totalPosts,2);assert.equal(all.totalViews,5);assert.equal(all.uniqueSources,1);
  assert.equal(all.undatedPosts,1);assert.equal(all.postTone.positive,2);
  assert.deepEqual(all.postToneByDay,[{date:'2026-11-02',positive:1,neutral:0,negative:0,unclassified:0}]);
  assert.equal(all.postsByDay[0].negative,1);
  assert.equal(all.ai.assessed,1);assert.equal(all.sentiment.negative,1);
  assert.equal(summary(read,'origin=general&from=2026-11-02&to=2026-11-02').totalPosts,1);
  const d=summary(read,'origin=dsns&unit=unit-158&category=regional&platform=vk');
  assert.equal(d.totalPosts,1);assert.equal(d.topPosts[0].id,official[0]);assert.equal(d.topSources[0].count,1);
  assert.equal(JSON.parse(read("/api/posts?origin=dsns")).status,503);
  assert.equal(d.totalViews,null);assert.equal(d.totalComments,0);assert.equal(d.postTone.unclassified,1);
  assert.equal(d.projection,true);
  const full=summary(createWorkspaceData({items:[{...snap.items.find(r=>r.origin==='dsns'),text:'Пожежа'}]}),'origin=dsns');
  assert.equal(full.projection,undefined);
  assert.deepEqual(full.postTone,{positive:0,neutral:0,negative:1,unclassified:0,estimated:1});
  assert.deepEqual(d.postToneByDay,[{date:'2026-11-02',positive:0,neutral:0,negative:0,unclassified:1}]);
  read.replaceAnalyticsScores(null);
  assert.equal(summary(read).ai.assessed,0);
  assert.deepEqual(summary(read).postToneByDay,all.postToneByDay);
  assert.equal(projectedRow({...snap.items[0]}),undefined);
  const edited=fields.slice();edited[16]=hash('edit');
  const withoutLive=await make([edited],{live_sequence:0,live_sha256:null}).decode();
  assert.equal(Object.keys((await analysisForArchive(analysis,withoutLive,hash)).assessments).length,0);
});
test('reject wrong content, duplicate IDs, metadata mismatches and invalid publisher values',async()=>{
  const {p,bytes}=make();
  for(const diff of [{rows:1},{sha256:hash('wrong')},{live_sequence:7},{base_sha256:'z'},{slot:4},{live_sha256:null}])
    await assert.rejects(decodeAnalyticsView({...p,...diff},bytes,hash));
  for(const [i,value] of [[1,''],[10,null],[11,-1],[16,'wrong'],[18,'maybe'],[19,1]]){
    const bad=fields.slice();bad[i]=value;await assert.rejects(make([bad]).decode());
  }
  await assert.rejects(make([fields,fields]).decode());
});
function reader(drive){
  let draws=0,replays=0,denials=0;
  const sources=[];
  const api=createAnalyticsReader({drive,registry:()=>sources,visible:()=>true,notify:()=>draws++,
    denied:()=>denials++,fallback:()=>replays++});
  return {api,counts:()=>({draws,replays,denials})};
}
const tick=()=>new Promise(r=>setImmediate(r));
test('fresh view needs no journal, shares reads, shows both tabs while ratings load, and rejects late session data',async()=>{
  const snapshot=await make().decode();
  let finish,submit,reads=0;
  const {api,counts}=reader({
    readAnalyticsView:async()=>{reads++;return snapshot;},
    readAnalysis:(_,opts)=>new Promise(r=>{finish=r;submit=opts.onVerified;}),
  });
  await Promise.all([api.refresh(),api.refresh(),api.refresh()]);
  assert.equal(reads,1);assert.equal(counts().replays,0);
  assert.equal(summary(api.current().read).postTone.positive,1);
  assert.equal(summary(api.current().read,'origin=dsns').totalPosts,1);
  submit(analysis);assert.equal(summary(api.current().read).ai.assessed,1);
  api.reset();const before=counts();
  finish(analysis);await tick();
  assert.deepEqual(counts(),before);assert.equal(api.current(),null);
});
test('preserve ratings on unchanged revisions, drop edited ones, keep last valid view on transient errors and clear on denial',async()=>{
  let next=await make().decode(),first=true;
  const {api,counts}=reader({
    readAnalyticsView:async()=>{if(next instanceof Error)throw next;return next;},
    readAnalysis:async()=>{if(first){first=false;return analysis;}throw new Error('outage');},
  });
  await api.refresh();await tick();assert.equal(summary(api.current().read).ai.assessed,1);
  next=await make([fields,official],{live_sequence:800001}).decode();
  await api.refresh(true);await tick();assert.equal(summary(api.current().read).ai.assessed,1);
  const edited=fields.slice();edited[16]=hash('edit');edited[17]=hash('edit stable');
  next=await make([edited,official],{live_sequence:800002}).decode();
  await api.refresh(true);await tick();assert.equal(summary(api.current().read).ai.assessed,0);
  next=new Error('network');await api.refresh(true);
  assert.ok(api.current().stale);assert.equal(counts().replays,1);
  next=Object.assign(new Error('denied'),{status:403});await api.refresh(true);
  assert.equal(counts().denials,1);assert.equal(api.current(),null);
});
test('fallback keeps recovered evidence in a separate sample and switches to complete data automatically',async()=>{
  const snap=await make().decode();
  let published=false;
  const {api,counts}=reader({
    readAnalyticsView:async()=>published?snap:null,
    readAnalysis:async sample=>{if(sample.partial)sample.items.push({...sample.items[0],id:'extra'});return analysis;},
  });
  const rows=[{id:'sample',text:'?',platform:'rss',origin:'general'}];
  api.useRecent(rows);await api.refresh();await tick();
  assert.equal(rows.length,1);assert.equal(api.current().snapshot.partial,true);
  assert.equal(summary(api.current().read).partial,true);
  assert.equal(summary(api.current().read).totalPosts,2);assert.equal(counts().replays,1);
  published=true;await api.refresh(true);api.useRecent([...rows]);
  assert.equal(api.current().snapshot,snap);assert.equal(summary(api.current().read).totalPosts,1);
});
test('owner verification, pointer checks, compressed payload cache, score identity and edited text',async t=>{
  const folder='fixture_folder',pointer='fixture_pointer',owner='fixture_owner';
  const old={files:[],id:fields[0],platform:'rss',text:'Дякую вам за допомогу!',views:1};
  const exact=hash(JSON.stringify(old)), stable=hash(JSON.stringify({files:[],id:old.id,platform:old.platform,text:old.text}));
  const raw=JSON.stringify({...scored,post_id:old.id,archive_row:old,content_sha256:exact,updated_at:generated_at});
  const score={id:'receipt_12345',name:'typesafe-score-'+hash('sample')+'-'+hash(raw)+'.json',
    owners:[{permissionId:owner}],lastModifyingUser:{permissionId:owner},sha256Checksum:hash(raw)};
  const input=fields.slice();input[17]=stable;
  let fixture=make([input]),trusted=true,bodyReads=0;
  const globals=['window','location','fetch'].map(k=>[k,globalThis[k]]);
  t.after(()=>{for(const [k,v] of globals)if(v===undefined)delete globalThis[k];else globalThis[k]=v;});
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:folder,authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location=new URL('https://test.invalid');
  globalThis.fetch=async url=>{
    const path=new URL(url).pathname;
    if(path==='/api/auth/login')return Response.json({authenticated:true,username:'test',session_token:'fixture',expires_in:3600});
    if(path==='/api/drive/named/analytics-view.json')return Response.json({file:{id:pointer}});
    if(path==='/api/drive/named/typesafe-catalog.json')return Response.json({file:null});
    if(path==='/api/drive/score-page')return Response.json({files:[score]});
    if(path==='/api/drive/file/'+folder)return Response.json({owners:score.owners});
    if(path==='/api/drive/file/'+pointer)return Response.json({owners:score.owners,lastModifyingUser:{permissionId:trusted?owner:'other'},sha256Checksum:hash(JSON.stringify(fixture.p))});
    if(path==='/api/drive/file/'+pointer+'/media')return Response.json(fixture.p);
    if(path==='/api/drive/file/'+fixture.p.id+'/media'){bodyReads++;return new Response(fixture.bytes);}
    if(path==='/api/drive/file/'+score.id+'/media')return new Response(raw);
    throw Error('Unexpected path '+path);
  };
  const drive=await import('./drive.mjs?analytics-view-test');await drive.passwordSignIn('test','fixture');
  const snap=await drive.readAnalyticsView();
  assert.equal(await drive.readAnalyticsView(snap),snap);assert.equal(bodyReads,1);
  assert.equal((await drive.readAnalysis(snap)).assessments[old.id].status,'completed');
  input[17]=hash('changed text');fixture=make([input],{live_sequence:800001});
  const edited=await drive.readAnalyticsView(snap);
  assert.equal(await drive.readAnalysis(edited),null);
  fixture=make([input],{live_sequence:800000});await assert.rejects(drive.readAnalyticsView(edited));
  trusted=false;await assert.rejects(drive.readAnalyticsView());
  drive.clearSession();
});

test('an archive revision overtaking a receipt keeps only identical original rows',()=>{
  const row={id:fields[0],platform:'rss',text:'Original'};
  const a={items:[row]},b={items:[{...row},{id:'fresh'}]},c={items:[{...row,text:'Edited'}]};
  assert.equal(unchangedScores(a,b,analysis).assessments[row.id],scored);
  assert.equal(unchangedScores(a,c,analysis),null);
  assert.equal(unchangedScores(a,{...b,partial:true},analysis),null);
});

function multipart(groups,changes={}){
  const files=new Map();
  const parts=groups.map((rows,i)=>{
    const id='analytics_part_'+i;
    const bytes=gzipSync(JSON.stringify({format:'argus-analytics-part-v2',rows}));
    files.set(id,bytes);
    return {id,slot:i%2,sha256:hash(bytes),rows:rows.length};
  });
  const p={...base,format:'argus-analytics-view-v2',slot:0,parts,rows:parts.reduce((s,r)=>s+r.rows,0),...changes};
  return {p,files,read:id=>files.get(id)};
}
const item=(id,discovered='')=>[id,...fields.slice(1),discovered];

test('multipart reads at most three files together, restores archive order and reuses only validated unchanged rows',async()=>{
  const groups=[[item('b'),item('x','2026-01-03')],[item('a')],[item('c')],[item('d')],[item('😀'),item('\uE000')]];
  groups[0][0][10]=['a'];groups[0][0][11]=999;
  const first=multipart(groups);
  let pending=0,maximum=0;
  const snap=await decodeAnalyticsParts(first.p,async(id,limit)=>{
    assert.equal(limit,10*1024*1024);
    maximum=Math.max(maximum,++pending);
    await tick();pending--;
    return first.read(id);
  },hash);
  assert.equal(maximum,3);
  assert.deepEqual(snap.items.map(r=>r.id),['x','😀','\uE000','d','c','b','a']);
  const a=summary(createWorkspaceData(snap));
  assert.equal(a.totalPosts,6);assert.equal(a.totalViews,30);
  assert.equal(a.postTone.positive,6);
  groups[2]=[item('e','2026-02-03')];
  const next=multipart(groups,{live_sequence:800001});
  const calls=[];
  const fresh=await decodeAnalyticsParts(next.p,id=>{calls.push(id);return next.read(id);},hash,snap);
  assert.deepEqual(calls,[next.p.parts[2].id]);
  assert.equal(fresh.items[0].id,'e');
  assert.equal(fresh.items[1],snap.items[0]);
  assert.equal(snap.items[0].id,'x');
  assert.ok(Object.isFrozen(fresh.items[1]));
});

test('multipart fails closed on duplicate IDs, wrong counts, unsupported parts, corrupt bytes or expired sessions',async()=>{
  const {p,read}=multipart([[item('a')],[item('b')]]);
  const ref=p.parts[0];
  for(const bad of [{parts:[]},{parts:[ref,ref]},{rows:1},{rows:500001},
    {parts:[{...ref,slot:2},p.parts[1]]},{parts:[{...ref,rows:25001}],rows:25001},
    {parts:Array.from({length:49},(_,i)=>({...ref,id:'file_invalid_'+i})),rows:49},
    {overview:{id:ref.id,sha256:ref.sha256}},{overview:{id:'broken',sha256:'bad'}}])
    assert.throws(()=>validateViewPointer({...p,...bad}));
  for(const fixture of [multipart([[item('same')],[item('same')]]),multipart([[fields]]),multipart([[item('x',42)]])])
    await assert.rejects(decodeAnalyticsParts(fixture.p,fixture.read,hash));
  const bad=gzipSync(JSON.stringify({format:'bad',rows:[item('a')]}));
  await assert.rejects(decodeAnalyticsParts({...p,parts:[{...ref,sha256:hash(bad)}],rows:1},()=>bad,hash));
  await assert.rejects(decodeAnalyticsParts(p,()=>bad,hash));
  const previous=await decodeAnalyticsParts(p,read,hash);
  await assert.rejects(decodeAnalyticsParts({...p,parts:[{...ref,rows:2}],rows:2},read,hash,previous));
  let live=true;
  await assert.rejects(decodeAnalyticsParts(p,id=>{live=false;return read(id);},hash,null,
    ()=>{if(!live)throw new Error('expired');}),/expired/);
  await assert.rejects(decodeAnalyticsParts(p,id=>{
    if(id===ref.id)throw new Error('bad shard');
    throw Object.assign(new Error('denied'),{status:403});
  },hash),/denied/);
});

test('Drive authenticates multipart pointer and overview before parts, skips unchanged snapshot and isolates sessions',async t=>{
  const folder='fixture_folder',pointer='fixture_pointer',owner='fixture_owner',overview='fixture_overview';
  const raw=JSON.stringify({totalPosts:2}), descriptor={id:overview,sha256:hash(raw)};
  const fixture=multipart([[item('a')],[item('b')]],{overview:descriptor});
  const pathLog=[];
  let trusted=true, overviewBody=raw;
  const globals=['window','location','fetch'].map(k=>[k,globalThis[k]]);
  t.after(()=>{for(const [k,v] of globals)if(v===undefined)delete globalThis[k];else globalThis[k]=v;});
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:folder,authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location=new URL('https://test.invalid');
  globalThis.fetch=async url=>{
    const path=new URL(url).pathname;
    if(path==='/api/auth/login')return Response.json({authenticated:true,username:'test',session_token:'fixture',expires_in:3600});
    if(path==='/api/drive/named/analytics-view.json')return Response.json({file:{id:pointer}});
    if(path==='/api/drive/file/'+folder)return Response.json({owners:[{permissionId:owner}]});
    if(path==='/api/drive/file/'+pointer)return Response.json({owners:[{permissionId:owner}],
      lastModifyingUser:{permissionId:trusted?owner:'other'},sha256Checksum:hash(JSON.stringify(fixture.p))});
    if(path==='/api/drive/file/'+pointer+'/media')return Response.json(fixture.p);
    if(path==='/api/drive/file/'+overview+'/media'){
      assert.equal(new URL(url).searchParams.get('limit'),'1048576');
      pathLog.push('overview');return new Response(overviewBody);
    }
    for(const [id,file] of fixture.files)if(path==='/api/drive/file/'+id+'/media'){
      pathLog.push(id);return new Response(file);
    }
    throw new Error('Unexpected path '+path);
  };
  const drive=await import('./drive.mjs?analytics-multipart-test');
  await drive.passwordSignIn('test','fixture');
  let priorFetch;
  const callback=async(p,current,fetchOverview)=>{
    pathLog.push('callback');priorFetch=fetchOverview;
    assert.equal(typeof current,'number');
    await assert.rejects(fetchOverview({...p.overview,id:'unrelated_file'}));
    assert.deepEqual(await fetchOverview(p.overview),{totalPosts:2});
  };
  const snap=await drive.readAnalyticsView(null,callback);
  assert.deepEqual(pathLog,['callback','overview',...fixture.files.keys()]);
  assert.equal(snap.viewDigest,hash(JSON.stringify(fixture.p)));
  pathLog.length=0;
  assert.equal(await drive.readAnalyticsView(snap,callback),snap);
  assert.deepEqual(pathLog,[]);
  trusted=false;await assert.rejects(drive.readAnalyticsView(snap,callback));trusted=true;
  assert.deepEqual(pathLog,[]);
  fixture.p.live_sequence--;
  await assert.rejects(drive.readAnalyticsView(snap,callback));assert.deepEqual(pathLog,[]);
  fixture.p.live_sequence+=2;
  overviewBody='{}';await assert.rejects(drive.readAnalyticsView(snap,callback));
  assert.deepEqual(pathLog,['callback','overview']);
  pathLog.length=0;overviewBody=raw;
  const next=await drive.readAnalyticsView(snap,callback);
  assert.deepEqual(pathLog,['callback','overview']);
  assert.equal(next.items[0],snap.items[0]);
  drive.clearSession();await assert.rejects(priorFetch(descriptor));
  await drive.passwordSignIn('test','fixture');
  pathLog.length=0;
  const third=await drive.readAnalyticsView(next,callback);
  assert.deepEqual(pathLog,['callback','overview',...fixture.files.keys()]);
  assert.notEqual(third.items[0],next.items[0]);
  drive.clearSession();
});

test('revision 2 binds estimates to verified rows before sorting, without inflating TypeSafe counts',async()=>{
  const rows=[item('trusted'),[...official,''],item('estimate'),item('empty')];
  rows[2][18]=rows[3][18]=null;
  async function load(estimates,revision=2,prior=null){
    const {p}=multipart([rows],{tone_revision:revision});
    const bytes=gzipSync(JSON.stringify({format:'argus-analytics-part-v2',rows,estimates}));
    p.parts[0].sha256=hash(bytes);
    return decodeAnalyticsParts(p,()=>bytes,hash,prior);
  }
  const snap=await load('-zn-');
  assert.equal(snap.toneRevision,2);
  const read=createWorkspaceData(snap);
  const general=summary(read),dsns=summary(read,'origin=dsns');
  assert.deepEqual(general.postTone,{positive:1,negative:1,neutral:0,unclassified:1,estimated:1});
  assert.deepEqual(dsns.postTone,{positive:0,negative:0,neutral:1,unclassified:0,estimated:1});
  assert.equal(general.ai.assessed,0);assert.equal(dsns.ai.assessed,0);
  assert.equal(general.postToneByDay[0].negative,1);
  for(const bad of [undefined,1,{},'-pn','-pn--','-x--','nn--','-pn\n'])
    await assert.rejects(load(bad));
  await assert.rejects(load('-zn-',3,snap));
  let fail=false;
  const {api,counts}=reader({readAnalyticsView:async()=>{if(fail)throw Error('transient');return snap;},readAnalysis:async()=>null});
  await api.refresh();fail=true;await api.refresh(true);await api.refresh();
  assert.equal(counts().replays,0);
  assert.ok(api.current().stale);
  api.reset();
});

test('the workspace never starts history for revised projections, even during upgrade from legacy data',async()=>{
  const {readFileSync}=await import('node:fs');
  const {runInNewContext}=await import('node:vm');
  const source=readFileSync(new URL('./workspace.mjs',import.meta.url),'utf8');
  const script=source.slice(source.indexOf('function primeAnalytics('),source.indexOf('function holdStartupPosts('));
  const snapshot={projection:true,toneRevision:2};
  let replay=0,scheduled=null;
  const scope={onAnalytics:()=>true,ArgusCloud:{authenticated:true},initialFeedPending:true,
    archiveDemanded:false,generation:1,startupFeedItems:null,demandHistory(){replay++;},
    analyticsReader:{refresh(){},current:()=>({snapshot})},setTimeout(fn){scheduled=fn;}};
  runInNewContext(script+';primeAnalytics()',scope);
  assert.equal(scheduled,null);assert.equal(replay,0);
  delete snapshot.toneRevision;
  scope.primeAnalytics();snapshot.toneRevision=2;scheduled();assert.equal(replay,0);
  delete snapshot.toneRevision;
  scope.primeAnalytics();scheduled();assert.equal(replay,1);
});
