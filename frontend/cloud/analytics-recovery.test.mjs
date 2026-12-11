import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {createWorkspaceData} from './workspace-data.mjs';
import {analysisForArchive} from './analysis.mjs';
const row={id:'test:1',platform:'rss',origin:'general',source_id:'s',text:'Пожежа',published_at:'2026-10-25T22:30:00Z',files:[]};
const hash=value=>createHash('sha256').update(value).digest('hex');
const sorted=value=>Array.isArray(value)?value.map(sorted):value&&typeof value==='object'?Object.fromEntries(Object.keys(value).sort().map(k=>[k,sorted(value[k])])):value;

test('publisher metrics sum available observations with honest coverage, including cached cloud summaries',()=>{
  const items=[row,{...row,id:'test:2',engagement:{views:100,likeCount:5}},
    {...row,id:'test:3',engagement:{reply_count:2,views:0}}];
  const expected={knownPosts:2,totalPosts:3,completePosts:0};
  for(const published of [null,{summaries:{'["general","","",""]':{totalPosts:3,totalViews:null,totalInteractions:null,postsByDay:[]}}}]){
    const summary=JSON.parse(createWorkspaceData({items},null,[],published)('/api/analytics/summary?origin=general')).body;
    assert.equal(summary.totalViews,100);assert.equal(summary.totalInteractions,7);assert.equal(summary.totalComments,2);
    assert.deepEqual(summary.metricCoverage.interactions,expected);
    assert.deepEqual(summary.metricCoverage.views,{knownPosts:2,totalPosts:3,completePosts:2});
  }
});

test('daily text tone follows the matched Kyiv dates even when all DSNS scores are inapplicable',()=>{
  const items=[
    {...row,text:'Дякую вам за допомогу!'},{...row,id:'unknown',text:''},
    {...row,id:'later',published_at:'2026-10-28T09:00:00Z',text:'Відомо про загибель двох людей.'},
    {...row,id:'undated',published_at:'',observed_at:row.published_at,
      text:'Верховна Рада України ухвалила закон про внесення змін до бюджету.'},
    {...row,id:'excluded',origin:'dsns'}
  ];
  const analysis={assessments:{[row.id]:{status:'completed',version:'argus-dsns-v1',
    assessments:{sentiment:{value:'not_applicable'}}}}};
  const prepared={totalPosts:4,undatedPosts:1,postsByDay:[{date:'2026-10-25',posts:3}],
    platformBreakdown:[{platform:'rss',count:4}],postToneByDay:[{date:'2026-10-25',positive:3}]};
  const expected=[
    {date:'2026-10-26',positive:1,neutral:0,negative:0,unclassified:1},
    {date:'2026-10-27',positive:0,neutral:0,negative:0,unclassified:0},
    {date:'2026-10-28',positive:0,neutral:0,negative:1,unclassified:0},
  ];
  for(const published of [null,{summaries:{'["general","","",""]':prepared}}]){
    const read=createWorkspaceData({items},analysis,[],published);
    const summary=JSON.parse(read('/api/analytics/summary?origin=general')).body;
    assert.equal(summary.aggregation.mode,published?'cloud':'verified_archive');
    assert.deepEqual(summary.postTone,{positive:1,neutral:1,negative:1,unclassified:1});
    assert.deepEqual(summary.postToneByDay,expected);
    assert.equal(summary.undatedPosts,1);
    assert.equal(summary.ai.sentimentNotApplicable,1);
    assert.deepEqual(summary.sentiment,{positive:0,neutral:0,negative:0});
    assert.deepEqual(summary.postsByDay.map(d=>[d.date,d.posts,d.positive+d.neutral+d.negative]),
      [['2026-10-26',2,0],['2026-10-27',0,0],['2026-10-28',1,0]]);
    const filtered=JSON.parse(read('/api/analytics/summary?origin=general&from=2026-10-27&to=2026-10-28')).body;
    assert.deepEqual(filtered.postToneByDay,expected.slice(1));
    assert.equal(filtered.totalPosts,1);
  }
});

test('LIVE overlay preserves unchanged assessments, rejects edited content even with the same base digest',async()=>{
  const original={...row,engagement:{views:4,likes:2}};
  const a={snapshot_sha256:'a'.repeat(64),assessments:{[row.id]:{status:'completed',content_sha256:hash(JSON.stringify(sorted(original)))}},reports:[{}]};
  const snapshot={snapshot_sha256:a.snapshot_sha256,liveSequence:1,items:[original,{...row,id:'test:new'}]};
  assert.equal(Object.keys((await analysisForArchive(a,snapshot,hash)).assessments).length,1);
  snapshot.items[0]={...original,text:'Змінена публікація'};
  assert.equal(Object.keys((await analysisForArchive(a,snapshot,hash)).assessments).length,0);
});

test('all analytics filters select the same IDs as the feed, including Kyiv dates and registry categories',()=>{
  const items=[row,{...row,id:'test:2',origin:'dsns'},{...row,id:'test:3',text:'Інше'},row];
  const response=createWorkspaceData({items},null,[{platform:'rss',id:'s',name:'Publisher',category:'media',region:'Kyiv'}]);
  const filters='origin=general&platform=rss&category=media&region=Kyiv&keyword=ПОЖЕЖА&from=2026-10-26&to=2026-10-26';
  const posts=JSON.parse(response('/api/posts?'+filters)).body.posts;
  const summary=JSON.parse(response('/api/analytics/summary?'+filters)).body;
  assert.equal(posts.length,1);assert.equal(summary.totalPosts,1);assert.equal(summary.uniqueSources,1);
  assert.equal(summary.totalViews,null);assert.equal(summary.ai.assessed,0);
  assert.equal(JSON.parse(response('/api/analytics/summary?'+filters+'&unused=1')).body.platformBreakdown[0].count,1);
});

test('a new isolated publication increments totals exactly once and empty periods are explicit',()=>{
  const summary=items=>JSON.parse(createWorkspaceData({items})('/api/analytics/summary?origin=general')).body;
  assert.equal(summary([row]).totalPosts,1);
  assert.equal(summary([row,{...row,id:'test:2'},row]).totalPosts,2);
  const empty=JSON.parse(createWorkspaceData({items:[row]})('/api/analytics/summary?from=2027-01-01')).body;
  assert.equal(empty.totalPosts,0);assert.equal(empty.totalViews,null);assert.deepEqual(empty.postsByDay,[]);
  assert.deepEqual(empty.postToneByDay,[]);
});

test('Drive reads TypeSafe for a live snapshot and retries a temporary archive outage',async()=>{
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:'folder_ident_12345',clientId:'abc.apps.googleusercontent.com'}};
  globalThis.location=new URL('https://argus.example.org');
  window.google=globalThis.google={accounts:{oauth2:{hasGrantedAllScopes:()=>true,
    initTokenClient:options=>({requestAccessToken:()=>options.callback({access_token:'isolated-test',expires_in:3600})})}}};
  const analysis={format:'argus-typesafe-v1',snapshot_sha256:'a'.repeat(64),reports:[],assessments:{[row.id]:{
    status:'completed',version:'argus-dsns-v1',content_sha256:hash(JSON.stringify(sorted(row))),assessments:{sentiment:{value:'negative'}}}}};
  const bytes=JSON.stringify(analysis),pointer={format:'argus-typesafe-catalog-v1',id:'analysis_file_12345',sha256:hash(bytes),snapshot_sha256:analysis.snapshot_sha256};
  let outage=false,reads=0;
  globalThis.fetch=async url=>{
    if(outage)return new Response('',{status:503});
    const u=new URL(url);
    if(u.searchParams.has('q'))return Response.json({files:[{id:'pointer_file_12345'}]});
    if(u.pathname.endsWith('pointer_file_12345'))return Response.json(pointer);
    reads++;return new Response(bytes);
  };
  const drive=await import('./drive.mjs?recovery-test');await drive.signIn();
  const snapshot={items:[row],snapshot_sha256:analysis.snapshot_sha256,liveSequence:1};
  assert.equal(Object.keys((await drive.readAnalysis(snapshot)).assessments).length,1);
  await drive.readAnalysis(snapshot);assert.equal(reads,1);
  outage=true;await assert.rejects(drive.readAnalysis(snapshot),/Google Drive/);
  outage=false;assert.equal(Object.keys((await drive.readAnalysis(snapshot)).assessments).length,1);
  drive.clearSession();
});

test('verified live score reaches sentiment and report, and an edited post loses its score',async()=>{
  const folder='folder_ident_12345', ident='verified_file_12345', owner='fixture-owner';
  const score={post_id:row.id,version:'argus-dsns-v1',updated_at:'2026-12-01T12:00:00.100+00:00',
    content_sha256:hash(JSON.stringify(sorted(row))),assessments:{sentiment:{value:'negative'}},excerpt:'Перевірений уривок'};
  const raw=JSON.stringify(score), sum=hash(raw), file={name:'typesafe-score-'+'b'.repeat(64)+'-'+sum+'.json',
    id:ident,owners:[{permissionId:owner}],lastModifyingUser:{permissionId:owner},sha256Checksum:sum};
  const olderRaw=JSON.stringify({...score,updated_at:'2026-12-01T12:00:00Z',assessments:{sentiment:{value:'positive'}}});
  const olderSum=hash(olderRaw);
  const olderFile={...file,id:'older_file_12345',sha256Checksum:olderSum,name:'typesafe-score-'+'c'.repeat(64)+'-'+olderSum+'.json'};
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:folder,authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location=new URL('https://argus.example.org');
  let catalogStatus=200;
  globalThis.fetch=async url=>{
    const path=new URL(url).pathname;
    if(path==='/api/auth/login')return Response.json({authenticated:true,username:'tester',session_token:'fixture',expires_in:3600});
    if(path==='/api/drive/named/typesafe-catalog.json')return Response.json({file:null},{status:catalogStatus});
    if(path==='/api/drive/score-page')return Response.json({files:[file,olderFile]});
    if(path==='/api/drive/file/'+folder)return Response.json({owners:[{permissionId:owner}]});
    if(path==='/api/drive/file/'+olderFile.id+'/media')return new Response(olderRaw);
    if(path==='/api/drive/file/'+ident+'/media')return new Response(raw);
    throw new Error('Unexpected fixture request');
  };
  const drive=await import('./drive.mjs?score-test');await drive.passwordSignIn('tester','fixture');
  const snapshot={items:[row],snapshot_sha256:'b'.repeat(64)};
  const analysis=await drive.readAnalysis(snapshot);
  const {archiveReport}=await import('./archive-report.mjs');
  const selection={period:'all',platform:'all',region:'all'};
  const report=archiveReport(snapshot,analysis,selection);
  assert.equal(report.statistics.posts,1);
  assert.equal(report.statistics.negative,1);assert.equal(report.statistics.assessed,1);
  assert.equal(await drive.readAnalysis({...snapshot,items:[{...row,text:'Edited'}]}),null);
  catalogStatus=502;
  assert.equal((await drive.readAnalysis(snapshot)).assessments[row.id].status,'completed');
  olderFile.lastModifyingUser=file.lastModifyingUser={permissionId:'other'};
  await assert.rejects(drive.readAnalysis(snapshot));
  catalogStatus=200;assert.equal(await drive.readAnalysis(snapshot),null);
});

test('exact score evidence fills partial reports, preserves current rows and rejects changed evidence',async t=>{
  const folder='folder_ident_12345', owner='fixture-owner';
  const archived={...row,sample:false,published_at:'2026-12-09T01:55:49+02:00',likes:2};
  const baseScore={post_id:archived.id,version:'argus-dsns-v1',updated_at:'2026-12-09T17:00:00Z',
    content_sha256:hash(JSON.stringify(sorted(archived))),assessments:{sentiment:{value:'negative'}},archive_row:archived};
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:folder,authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location=new URL('https://argus.example.org');
  let exported=baseScore, trusted=true;
  t.mock.method(globalThis,'fetch',async url=>{
    const path=new URL(url).pathname,raw=JSON.stringify(exported),sum=hash(raw);
    if(path==='/api/auth/login')return Response.json({authenticated:true,username:'tester',session_token:'fixture',expires_in:3600});
    if(path==='/api/drive/named/typesafe-catalog.json')return Response.json({file:null});
    if(path==='/api/drive/score-page')return Response.json({files:[{
      id:'verified_file_12345',name:'typesafe-score-'+'b'.repeat(64)+'-'+sum+'.json',sha256Checksum:sum,
      owners:[{permissionId:owner}],lastModifyingUser:{permissionId:trusted?owner:'another-owner'}}]});
    if(path==='/api/drive/file/'+folder)return Response.json({owners:[{permissionId:owner}]});
    if(path==='/api/drive/file/verified_file_12345/media')return new Response(raw);
    throw new Error('Unexpected fixture request');
  });
  const drive=await import('./drive.mjs?score-hydration-test');await drive.passwordSignIn('tester','fixture');
  t.after(()=>drive.clearSession());
  const partial={items:[],partial:true},analysis=await drive.readAnalysis(partial);
  assert.deepEqual(partial.items,[archived]);
  const {archiveReport}=await import('./archive-report.mjs');
  for(const period of ['24h','7d']){
    const report=archiveReport(partial,analysis,{period,platform:'all',region:'all'},new Date('2026-12-09T17:30:00Z'));
    assert.equal(report.statistics.assessed,1);assert.equal(report.statistics.negative,1);
    assert.equal(report.coverage,'partial');
  }
  const complete={items:[]};assert.equal(await drive.readAnalysis(complete),null);assert.deepEqual(complete.items,[]);
  const changed={...archived,text:'Edited'};
  assert.equal(await drive.readAnalysis({items:[changed],partial:true}),null);
  assert.equal(changed.text,'Edited');
  const metrics={...archived,likes:99,engagement:{views:123},observed_at:'2026-12-09T17:10:00Z'};
  const retained={items:[metrics],partial:true};
  assert.equal((await drive.readAnalysis(retained)).assessments[archived.id].status,'completed');
  assert.equal(retained.items[0],metrics);assert.equal(metrics.likes,99);
  assert.equal(await drive.readAnalysis({items:[{...metrics,confidential:true}],partial:true}),null);
  const largeRow={...archived,text:'Публічний допис '.repeat(2000)};
  exported={...baseScore,archive_row:largeRow,content_sha256:hash(JSON.stringify(sorted(largeRow)))};
  const size=Buffer.byteLength(JSON.stringify(exported));assert.ok(size>16384&&size<1024*1024);
  const large={items:[],partial:true};
  assert.equal((await drive.readAnalysis(large)).assessments[archived.id].status,'completed');
  assert.deepEqual(large.items,[largeRow]);
  exported={...baseScore,archive_row:{...archived,text:'Tampered'}};
  const tampered={items:[],partial:true};assert.equal(await drive.readAnalysis(tampered),null);assert.deepEqual(tampered.items,[]);
  exported=baseScore;trusted=false;
  const untrusted={items:[],partial:true};assert.equal(await drive.readAnalysis(untrusted),null);assert.deepEqual(untrusted.items,[]);
});

test('recovered rows follow verified receipt time, reject tied revisions and never replace current rows',async t=>{
  const folder='folder_ident_12345',owner='fixture-owner';
  const older={...row,text:'Older revision'},newer={...row,text:'Newer revision'};
  const score=(archive_row,updated_at,sentiment)=>({post_id:row.id,version:'argus-dsns-v1',updated_at,
    archive_row,content_sha256:hash(JSON.stringify(sorted(archive_row))),assessments:{sentiment:{value:sentiment}}});
  const oldScore=score(older,'2026-12-09T16:00:00Z','positive');
  const newScore=score(newer,'2026-12-09T17:00:00Z','negative');
  let values=[];
  const fixtures=()=>values.map((value,i)=>{
    const raw=JSON.stringify(value),sum=hash(raw);
    return {raw,file:{id:'verified_file_1234'+i,name:'typesafe-score-'+String(i+1).repeat(64)+'-'+sum+'.json',
      sha256Checksum:sum,owners:[{permissionId:owner}],lastModifyingUser:{permissionId:owner}}};
  });
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:folder,authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location=new URL('https://argus.example.org');
  t.mock.method(globalThis,'fetch',async url=>{
    const path=new URL(url).pathname,files=fixtures();
    if(path==='/api/auth/login')return Response.json({authenticated:true,username:'tester',session_token:'fixture',expires_in:3600});
    if(path==='/api/drive/named/typesafe-catalog.json')return Response.json({file:null});
    if(path==='/api/drive/score-page')return Response.json({files:files.map(x=>x.file)});
    if(path==='/api/drive/file/'+folder)return Response.json({owners:[{permissionId:owner}]});
    const file=files.find(x=>path==='/api/drive/file/'+x.file.id+'/media');
    if(file)return new Response(file.raw);
    throw new Error('Unexpected fixture request');
  });
  const drive=await import('./drive.mjs?recovered-revisions');await drive.passwordSignIn('tester','fixture');
  t.after(()=>drive.clearSession());
  for(const order of [[oldScore,newScore],[newScore,oldScore]]){
    values=order;
    const snapshot={items:[],partial:true},result=await drive.readAnalysis(snapshot);
    assert.deepEqual(snapshot.items,[newer]);
    assert.equal(result.assessments[row.id].assessments.sentiment.value,'negative');
  }
  values=[oldScore,newScore];
  const current={...row,text:'Current authoritative revision'},snapshot={items:[current],partial:true};
  assert.equal(await drive.readAnalysis(snapshot),null);assert.equal(snapshot.items[0],current);
  const tied={...oldScore,updated_at:newScore.updated_at};
  for(const order of [[tied,newScore],[newScore,tied]]){
    values=order;
    const snapshot={items:[],partial:true},result=await drive.readAnalysis(snapshot);
    assert.deepEqual(snapshot.items,[]);assert.equal(result.assessments[row.id],undefined);
  }
  values=[tied,newScore,{...newScore,updated_at:'2026-12-09T18:00:00Z'}];
  const resolved={items:[],partial:true},result=await drive.readAnalysis(resolved);
  assert.deepEqual(resolved.items,[newer]);assert.equal(result.assessments[row.id].updated_at,'2026-12-09T18:00:00Z');
});

test('live scores become usable while the legacy TypeSafe catalog is stalled',async t=>{
  const folder='folder_ident_12345',owner='fixture-owner';
  const score={post_id:row.id,version:'argus-dsns-v1',updated_at:'2026-12-09T17:00:00Z',
    content_sha256:hash(JSON.stringify(sorted(row))),assessments:{sentiment:{value:'negative'}}};
  const raw=JSON.stringify(score),sum=hash(raw);
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:folder,authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location=new URL('https://argus.example.org');
  let release,ready,timer;
  const gate=new Promise(resolve=>{release=resolve;});
  const verified=new Promise(resolve=>{ready=resolve;});
  t.mock.method(globalThis,'fetch',async url=>{
    const path=new URL(url).pathname;
    if(path==='/api/auth/login')return Response.json({authenticated:true,username:'tester',session_token:'fixture',expires_in:3600});
    if(path==='/api/drive/named/typesafe-catalog.json'){await gate;return Response.json({file:null});}
    if(path==='/api/drive/score-page')return Response.json({files:[{
      id:'verified_file_12345',name:'typesafe-score-'+'b'.repeat(64)+'-'+sum+'.json',sha256Checksum:sum,
      owners:[{permissionId:owner}],lastModifyingUser:{permissionId:owner}}]});
    if(path==='/api/drive/file/'+folder)return Response.json({owners:[{permissionId:owner}]});
    if(path==='/api/drive/file/verified_file_12345/media')return new Response(raw);
    throw new Error('Unexpected fixture request');
  });
  const drive=await import('./drive.mjs?live-before-catalog');await drive.passwordSignIn('tester','fixture');
  let finished=false;
  const reading=drive.readAnalysis({items:[row],partial:true},{onVerified:value=>ready(value)}).finally(()=>{finished=true;});
  try{
    const value=await Promise.race([verified,new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('live score waited for legacy catalog')),1000);})]);
    assert.equal(value.assessments[row.id].status,'completed');assert.equal(finished,false);
  }finally{clearTimeout(timer);release();await reading;drive.clearSession();}
});

test('verified receipts are fetched four at a time and applied in source order, with no writes after cancellation',async t=>{
  const folder='folder_ident_12345',owner='fixture-owner';
  const items=Array.from({length:9},(_,i)=>({...row,id:'test:'+i}));
  const files=items.map((post,i)=>{
    const raw=JSON.stringify({post_id:post.id,version:'argus-dsns-v1',updated_at:'2026-12-09T17:00:00Z',
      content_sha256:hash(JSON.stringify(sorted(post))),assessments:{sentiment:{value:'positive'}}});
    const sum=hash(raw);
    return {raw,file:{id:'verified_file_1234'+i,name:'typesafe-score-'+String(i+1).repeat(64)+'-'+sum+'.json',
      sha256Checksum:sum,owners:[{permissionId:owner}],lastModifyingUser:{permissionId:owner}}};
  });
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:folder,authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location=new URL('https://argus.example.org');
  let requests=0,active=0,peak=0,published=false;
  const cancellation=new AbortController();
  t.mock.method(globalThis,'fetch',async url=>{
    const path=new URL(url).pathname;
    if(path==='/api/auth/login')return Response.json({authenticated:true,username:'tester',session_token:'fixture',expires_in:3600});
    if(path==='/api/drive/named/typesafe-catalog.json')return Response.json({file:null});
    if(path==='/api/drive/score-page')return Response.json({files:files.map(f=>f.file).reverse()});
    if(path==='/api/drive/file/'+folder)return Response.json({owners:[{permissionId:owner}]});
    const i=files.findIndex(x=>path==='/api/drive/file/'+x.file.id+'/media');
    if(i<0)throw new Error('Unexpected fixture request');
    requests++;peak=Math.max(peak,++active);
    await new Promise(resolve=>setTimeout(resolve,i%4===0?15:1));
    if(!cancellation.signal.aborted)cancellation.abort();
    active--;return new Response(files[i].raw);
  });
  const drive=await import('./drive.mjs?bounded-score-reads');await drive.passwordSignIn('tester','fixture');
  t.after(()=>drive.clearSession());
  await assert.rejects(drive.readAnalysis({items},{signal:cancellation.signal,onVerified:()=>{published=true;}}),{name:'AbortError'});
  assert.equal(published,false);assert.equal(requests,4);
  const result=await drive.readAnalysis({items});
  assert.equal(peak,4);assert.equal(requests,13);
  assert.deepEqual(Object.keys(result.assessments),items.map(p=>p.id));
  await drive.readAnalysis({items});
  assert.equal(requests,13);
});

async function scoreFixture(t,name){
  const folder='folder_ident_12345',owner='fixture-owner';
  const items=Array.from({length:6},(_,i)=>({...row,id:'test:'+i}));
  const score=post=>({post_id:post.id,version:'argus-dsns-v1',updated_at:'2026-12-09T17:00:00Z',
    content_sha256:hash(JSON.stringify(sorted(post))),assessments:{sentiment:{value:'positive'}}});
  const entries=items.slice(1).map((post,i)=>{
    const raw=JSON.stringify(score(post)),sum=hash(raw);
    return {raw,reads:0,file:{id:'fixture_score_file_'+i,name:'typesafe-score-'+String(i+1).repeat(64)+'-'+sum+'.json',
      sha256Checksum:sum,owners:[{permissionId:owner}],lastModifyingUser:{permissionId:owner}}};
  });
  const snapshot={items,snapshot_sha256:'b'.repeat(64)};
  const bytes=JSON.stringify({format:'argus-typesafe-v1',snapshot_sha256:snapshot.snapshot_sha256,reports:[],
    assessments:{[items[0].id]:{...score(items[0]),status:'completed'}}});
  const pointer={format:'argus-typesafe-catalog-v1',id:'fixture_legacy_data',sha256:hash(bytes),snapshot_sha256:snapshot.snapshot_sha256};
  const state={entries,snapshot,legacy:false};
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{folderId:folder,authBaseUrl:'https://auth.fixture.invalid'}};
  globalThis.location=new URL('https://argus.example.org');
  t.mock.method(globalThis,'fetch',async url=>{
    const path=new URL(url).pathname;
    if(path==='/api/auth/login')return Response.json({authenticated:true,username:'tester',session_token:'fixture',expires_in:3600});
    if(path==='/api/drive/named/typesafe-catalog.json')return Response.json({file:state.legacy?{id:'fixture_legacy_pointer'}:null},{status:state.legacyStatus||200});
    if(path==='/api/drive/file/fixture_legacy_pointer/media')return Response.json(pointer);
    if(path==='/api/drive/file/fixture_legacy_data/media')return new Response(bytes);
    if(path==='/api/drive/score-page')return Response.json({files:entries.map(e=>e.file)},{status:state.listStatus||200});
    if(path==='/api/drive/file/'+folder)return Response.json({owners:[{permissionId:owner}]});
    const entry=entries.find(e=>path==='/api/drive/file/'+e.file.id+'/media');
    if(!entry)throw new Error('Unexpected fixture request');
    entry.reads++;
    if(state.gate)await state.gate;
    return new Response(entry.override??entry.raw,{status:entry.status||200});
  });
  const drive=await import('./drive.mjs?'+name);
  await drive.passwordSignIn('tester','fixture');
  t.after(()=>drive.clearSession());
  state.read=options=>drive.readAnalysis(snapshot,options);
  return state;
}

test('a report and workspace share active receipt reads but independently cancel and verify',async t=>{
  const state=await scoreFixture(t,'shared-score-files');
  state.entries[4].file.createdTime='2026-12-09T17:05:00Z';
  state.entries[0].file.createdTime='2026-12-08T12:30:00Z';
  const abort=new AbortController(),seen=[];
  let release;
  state.gate=new Promise(resolve=>{release=resolve;});
  const cancelled=state.read({signal:abort.signal,onVerified:()=>seen.push('cancelled')});
  const complete=state.read({onVerified:v=>seen.push(Object.keys(v.assessments)[0])});
  await new Promise(resolve=>setImmediate(resolve));
  abort.abort();
  release();
  await assert.rejects(cancelled,{name:'AbortError'});
  assert.equal(Object.keys((await complete).assessments).length,5);
  assert.equal(seen[0],'test:5');
  assert.ok(!seen.includes('cancelled'));
  assert.deepEqual(state.entries.map(e=>e.reads),[1,1,1,1,1]);
});

test('a temporary receipt failure and a checksum mismatch do not hide later verified scores or cache an incomplete read',async t=>{
  const {read,entries}=await scoreFixture(t,'retry-score-files');
  entries[0].status=503;
  entries[2].override=entries[1].raw;
  const partial=await read();
  assert.equal(partial.incomplete,true);
  assert.deepEqual(Object.keys(partial.assessments),['test:2','test:4','test:5']);
  entries[0].status=200;
  delete entries[2].override;
  const complete=await read();
  assert.ok(!complete.incomplete);
  assert.deepEqual(Object.keys(complete.assessments),['test:1','test:2','test:3','test:4','test:5']);
  assert.deepEqual(entries.map(e=>e.reads),[2,1,2,1,1]);
  assert.equal(await read(),complete);
});

test('an unreadable JSON receipt is isolated even when the stored digest matches',async t=>{
  const {read,entries}=await scoreFixture(t,'malformed-score-files');
  for(const [i,raw] of ['null','{'].entries()){
    const entry=entries[i],sum=hash(raw);
    entry.raw=raw;
    entry.file.name=entry.file.name.replace(entry.file.sha256Checksum,sum);
    entry.file.sha256Checksum=sum;
  }
  const partial=await read();
  assert.equal(partial.incomplete,true);
  assert.deepEqual(Object.keys(partial.assessments),['test:3','test:4','test:5']);
});

test('either verified score source can survive the other being unavailable',async t=>{
  const state=await scoreFixture(t,'independent-score-sources');
  state.legacy=true;
  state.listStatus=503;
  const base=await state.read();
  assert.equal(base.incomplete,true);
  assert.deepEqual(Object.keys(base.assessments),['test:0']);
  state.listStatus=200;
  state.legacyStatus=502;
  const live=await state.read();
  assert.equal(live.incomplete,true);
  assert.equal(Object.keys(live.assessments).length,5);
  state.legacyStatus=200;
  const restored=await state.read();
  assert.ok(!restored.incomplete);
  assert.equal(Object.keys(restored.assessments).length,6);
});

test('failed receipts without a single verified assessment reject instead of looking empty',async t=>{
  const {read,entries}=await scoreFixture(t,'score-outage');
  for(const entry of entries)entry.status=503;
  await assert.rejects(read(),{status:503});
});

test('access denial from either source takes precedence over partial results',async t=>{
  const state=await scoreFixture(t,'score-denied');
  state.legacy=true;
  state.entries[0].status=503;
  state.entries[1].status=403;
  await assert.rejects(state.read(),{status:403});
  assert.equal(state.entries[4].reads,0);
  state.entries[1].status=200;
  state.legacyStatus=403;
  let published=false;
  await assert.rejects(state.read({onVerified:()=>{published=true;}}),{status:403});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(published,false);
});

test('a receipt 401 invalidates a session even with a usable legacy catalog',async t=>{
  const state=await scoreFixture(t,'score-expired');
  state.legacy=true;
  state.entries[3].status=401;
  await assert.rejects(state.read(),{status:401});
  assert.equal(state.entries[4].reads,0);
});

// Include the view protocol and idle model checks in the Pages gate.
import './analytics-view.test.mjs';
import './post-tone-warm.test.mjs';

import {overviewReader,createAnalyticsReader as overviewSession} from './analytics-reader.mjs';
function quickFixture(){
  const pointer={base_sha256:'a'.repeat(64),live_sequence:19,live_sha256:'b'.repeat(64),
    generated_at:new Date().toISOString(),rows:2,overview:{id:'overview_1234',sha256:'c'.repeat(64)}};
  const items=[{...row,views:100},{...row,id:'other',origin:'dsns',likes:3,comments:1}];
  const read=createWorkspaceData({items});
  const general=JSON.parse(read('/api/analytics/summary?origin=general&includeUnmarked=1')).body;
  const dsns=JSON.parse(read('/api/analytics/summary?origin=dsns')).body;
  const doc={...pointer,format:'argus-analytics-overview-v1',summaries:{general,dsns}};
  return {pointer,doc};
}
test('the initial overview only serves whole feeds for the checked revision, without inferred AI scores',()=>{
  const {pointer,doc}=quickFixture();
  delete doc.summaries.general.postToneByDay;
  const read=overviewReader(pointer,doc);
  const summary=q=>JSON.parse(read('/api/analytics/summary?'+q));
  const body=summary('origin=general&includeUnmarked=1&platform=all&category=all').body;
  assert.equal(body.totalViews,100);assert.equal(body.overview,true);assert.equal(body.ai,undefined);
  assert.deepEqual(body.postTone,doc.summaries.general.postTone);
  assert.equal(body.postToneByDay,undefined);
  assert.equal(summary('origin=dsns').body.totalInteractions,4);
  for(const q of ['origin=general','origin=dsns&unit=unknown','origin=dsns&from=2026-11-01','origin=dsns&platform=rss'])
    assert.equal(summary(q).status,503);
  assert.equal(JSON.parse(read('/api/posts')).status,503);
  assert.throws(()=>overviewReader(pointer,{...doc,live_sequence:20}));
  doc.summaries.general.postTone.positive=400;
  assert.throws(()=>overviewReader(pointer,doc));
});
test('a small checked overview paints both tabs before parts arrive and survives a part outage',async()=>{
  const {pointer,doc}=quickFixture();
  let finish,restores=0;
  const drive={readAnalyticsView:async(previous,onPointer)=>{
    await onPointer(pointer,1,async()=>doc);
    return new Promise((resolve,reject)=>{finish=reject;});
  }};
  const api=overviewSession({drive,registry:()=>[],visible:()=>true,notify:()=>{},denied:()=>{},fallback:()=>restores++});
  const pending=api.refresh();
  await new Promise(r=>setImmediate(r));
  assert.equal(api.current().snapshot.overview,true);
  api.useRecent([row]);
  assert.equal(JSON.parse(api.current().read('/api/analytics/summary?origin=dsns')).body.totalPosts,1);
  finish(new Error('part unavailable'));await pending;
  assert.equal(api.current().stale,true);assert.equal(restores,1);
  api.reset();assert.equal(api.current(),null);
});
test('feed prefetch stops at the small overview and opens the full filter dataset only on navigation',async()=>{
  const {pointer,doc}=quickFixture();
  let visible=false,reads=0;
  const drive={readAnalyticsView:async(previous,onPointer,wantRows)=>{
    await onPointer(pointer,1,async()=>doc);
    if(!wantRows())return undefined;
    reads++;
    return {projection:true,items:[],updated_at:pointer.generated_at};
  },readAnalysis:async()=>null};
  const api=overviewSession({drive,registry:()=>[],visible:()=>visible,notify:()=>{},denied:()=>{},fallback:()=>{}});
  await api.refresh();
  assert.equal(api.current().snapshot.overview,true);assert.equal(reads,0);
  visible=true;await api.refresh();assert.equal(reads,1);assert.equal(api.current().snapshot.projection,true);
  api.reset();
});

test('the first overview exposes preliminary tone and daily trends only with a matching revision',()=>{
  const {pointer,doc}=quickFixture();
  pointer.tone_revision=2;
  assert.throws(()=>overviewReader(pointer,doc));
  doc.tone_revision=2;
  for(const entry of Object.values(doc.summaries)){
    entry.postTone={positive:0,negative:0,neutral:0,unclassified:1};
    entry.postToneV2={positive:0,negative:1,neutral:0,unclassified:0,estimated:1};
    entry.postToneByDay=[{date:entry.postsByDay[0].date,positive:0,negative:1,neutral:0,unclassified:0}];
  }
  const read=overviewReader(pointer,doc);
  for(const origin of ['general&includeUnmarked=1','dsns']){
    const body=JSON.parse(read('/api/analytics/summary?origin='+origin)).body;
    assert.equal(body.postTone.estimated,1);assert.equal(body.postToneByDay[0].negative,1);
    assert.equal(body.ai,undefined);
  }
  const {general}=doc.summaries;
  general.postToneV2.estimated=2;
  assert.throws(()=>overviewReader(pointer,doc));
  general.postToneV2.estimated=1;
  Object.assign(general.postToneByDay[0],{negative:0,positive:1});
  assert.throws(()=>overviewReader(pointer,doc));
});
