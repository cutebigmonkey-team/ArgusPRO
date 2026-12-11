import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {gzipSync} from 'node:zlib';
import {decodeAnalyticsView,projectedRow} from './analytics-view.mjs';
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
  assert.equal(all.ai.assessed,1);assert.equal(all.sentiment.negative,1);
  assert.equal(summary(read,'origin=general&from=2026-11-02&to=2026-11-02').totalPosts,1);
  const d=summary(read,'origin=dsns&unit=unit-158&category=regional&platform=vk');
  assert.equal(d.totalPosts,1);assert.equal(d.topPosts[0].id,official[0]);assert.equal(d.topSources[0].count,1);
  assert.equal(JSON.parse(read("/api/posts?origin=dsns")).status,503);
  assert.equal(d.totalViews,null);assert.equal(d.totalComments,0);assert.equal(d.postTone.unclassified,1);
  read.replaceAnalyticsScores(null);
  assert.equal(summary(read).ai.assessed,0);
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
