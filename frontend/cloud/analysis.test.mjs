import test from 'node:test';
import assert from 'node:assert/strict';
import {createWorkspaceData} from './workspace-data.mjs';
import {validateAnalysis,analysisForArchive} from './analysis.mjs';
import {archiveReport,readReportComments} from './archive-report.mjs';
import {createHash} from 'node:crypto';
const p={id:'one',platform:'rss',source_name:'ДСНС',text:'synthetic',published_at:'2026-10-30T10:00:00Z',files:[]};
const a={format:'argus-typesafe-v1',snapshot_sha256:'a'.repeat(64),reports:[],assessments:{one:{status:'completed',version:'argus-dsns-v1',needs_review:false,
  assessments:{topic:{value:'fire'},sentiment:{value:'negative'},critical:{value:true},complaint:{value:true},relevance:{value:true},resonance:{value:null},risk:{value:'high'}}}}};
test('classified topics, DSNS relevance, risk and sentiment reach the existing analytics contract',()=>{
  const response=createWorkspaceData({items:[p,{...p,id:'two'}]},a);
  const s=JSON.parse(response('/api/analytics/summary')).body;
  assert.equal(s.sentiment.negative,1);assert.equal(s.sentiment.neutral,0);
  assert.equal(s.ai.assessed,1);assert.equal(s.ai.unassessed,1);assert.equal(s.ai.relevant,1);assert.equal(s.ai.critical,1);
  assert.equal(s.ai.highRisk,1);assert.equal(s.ai.resonance,0);assert.equal(s.topics[0].label,'Пожежі');
  assert.equal(s.postsByDay[0].negative,1);
  assert.equal(JSON.parse(response('/api/analytics/summary?from=2026-10-31')).body.ai.assessed,0);
});
test('missing, blocked and uncertain results are never neutral or assessed',()=>{
  for(const status of ['blocked_privacy','uncertain','pending_budget']){
    const copy=structuredClone(a);copy.assessments.one.status=status;
    const s=JSON.parse(createWorkspaceData({items:[p]},copy)('/api/analytics/summary')).body;
    assert.equal(s.ai.assessed,0);assert.equal(s.ai.unassessed,1);assert.equal(s.sentiment.neutral,0);
  }
});
test('valid not-applicable assessments retain topics and stay distinct from uncertain and unassessed posts',()=>{
  const items=[{...p,id:'general',origin:'general'},{...p,id:'official',origin:'dsns'},
    {...p,id:'unassessed',origin:'general'}];
  const completed=()=>({status:'completed',version:'argus-dsns-v1',assessments:{
    sentiment:{value:'not_applicable'},topic:{value:'fire'}}});
  const analysis={assessments:{general:completed(),official:completed()}};
  const read=origin=>JSON.parse(createWorkspaceData({items},analysis)('/api/analytics/summary'+(origin?'?origin='+origin:''))).body;
  const all=read('');
  assert.deepEqual(all.sentiment,{positive:0,neutral:0,negative:0});
  assert.equal(all.ai.assessed,2);assert.equal(all.ai.unassessed,1);
  assert.equal(all.ai.sentimentNotApplicable,2);assert.equal(all.ai.sentimentUncertain,0);
  assert.equal(all.topics[0].count,2);assert.equal(all.topicSentiment[0].notApplicable,2);
  assert.equal(all.topicSentiment[0].unknown,0);
  assert.equal(read('general').ai.assessed,1);assert.equal(read('dsns').ai.sentimentNotApplicable,1);
  analysis.assessments.general.assessments.sentiment.value=null;
  const mixed=read('');
  assert.equal(mixed.ai.sentimentNotApplicable,1);assert.equal(mixed.ai.sentimentUncertain,1);
  assert.equal(mixed.ai.unassessed,1);assert.equal(mixed.topicSentiment[0].notApplicable,1);
  assert.equal(mixed.topicSentiment[0].unknown,1);assert.equal(mixed.sentiment.neutral,0);
});
test('invalid analysis format fails closed',()=>{assert.throws(()=>validateAnalysis({}));assert.equal(validateAnalysis(a),a);});

test('after the archive changes only byte-matching completed assessments are reused',async()=>{
  const hash=bytes=>createHash('sha256').update(bytes).digest('hex');
  const records=['one','two','new'].map(id=>({...p,id}));
  const analysis={...a,assessments:Object.fromEntries(records.slice(0,2).map(item=>[item.id,
    {...a.assessments.one,content_sha256:hash(JSON.stringify(Object.fromEntries(Object.entries(item).sort(([a],[b])=>a.localeCompare(b)))))}]))};
  records[1].text+=' edited';
  const snapshot={items:records,snapshot_sha256:'b'.repeat(64)};
  const verified=await analysisForArchive(analysis,snapshot,hash);
  assert.deepEqual(Object.keys(verified.assessments),['one']);
  assert.deepEqual(verified.reports,[]);
  const report=archiveReport(snapshot,verified,{period:'all',platform:'all',region:'all',dsns:false},new Date('2026-11-03T12:00:00Z'));
  assert.equal(report.statistics.posts,3);
  assert.equal(report.statistics.assessed,1);
  assert.deepEqual(report.evidence.negative,['one']);
});

test('on-demand report filters by Kyiv day, platform, region and source without TypeSafe',()=>{
  const current={...p,published_at:'2026-10-24T21:00:00Z',origin:'dsns',region:'Київ'};
  const items=[current,...[{sample:true},{origin:'general'},{region:'Львів'},{platform:'telegram'},
    {published_at:'2026-10-24T20:59:59Z'},{published_at:'2026-10-25T23:00:00Z'},{published_at:''}].map((change,i)=>({...current,id:String(i),...change}))];
  const r=archiveReport({items},null,{period:'today',platform:'rss',region:'Київ',dsns:true},new Date('2026-10-25T18:00:00Z'));
  assert.deepEqual(r.recent,['one']);
  assert.equal(r.statistics.posts,1);
  assert.equal(r.statistics.assessed,0);
  assert.equal(r.statistics.negative_percent,null);
  assert.equal(r.statistics.engagement,null);
});

test('daily totals, platform totals and topic sentiment reconcile including uncertain topics',()=>{
  const items=[
    {...p,id:'one',published_at:'2026-10-27T22:30:00Z'}, // 28 October in Kyiv
    {...p,id:'two',published_at:'2026-10-30T10:00:00Z',platform:'telegram'},
    {...p,id:'unknown',published_at:'',observed_at:'2026-10-30T10:00:00Z'},
    {...p,id:'old',published_at:'2010-01-01T10:00:00Z'},
    {...p,id:'future',published_at:'2099-01-01T10:00:00Z'},
    {...p,id:'sample',sample:true}];
  const copy=structuredClone(a);
  copy.assessments.two=structuredClone(copy.assessments.one);
  copy.assessments.two.assessments.topic.value=null;
  copy.assessments.two.assessments.sentiment.value='positive';
  copy.assessments.unknown=structuredClone(copy.assessments.one);
  const read=q=>JSON.parse(createWorkspaceData({items},copy)('/api/analytics/summary'+q)).body;
  const s=read('');
  assert.equal(s.totalPosts,4);assert.equal(s.undatedPosts,1);
  assert.equal(s.platformBreakdown.reduce((n,b)=>n+b.count,0),s.totalPosts);
  assert.equal(s.postsByDay.reduce((n,d)=>n+d.posts,0)+s.undatedPosts,s.totalPosts);
  assert.equal(s.postsByDay.find(d=>d.date==='2026-10-28').posts,1);
  assert.equal(s.postsByDay.find(d=>d.date==='2026-10-29').posts,0);
  for(const tone of ['positive','neutral','negative']){
    assert.equal(s.postsByDay.reduce((n,d)=>n+d[tone],0)+s.undatedSentiment[tone],s.sentiment[tone]);
    assert.equal(s.topicSentiment.reduce((n,t)=>n+t[tone],0),s.sentiment[tone]);
  }
  assert.equal(s.topicSentiment.find(t=>t.topic==='unclassified').positive,1);
  const day=read('?from=2026-10-28&to=2026-10-28');
  assert.equal(day.totalPosts,1);assert.equal(day.sentiment.negative,1);
  assert.equal(read('?platform=telegram').totalPosts,1);
  assert.equal(read('?from=2026-10-29&to=2026-10-30').totalPosts,1);
  assert.equal(s.totalViews,null);assert.equal(s.totalInteractions,null);
});

test('Kyiv day boundaries include both offsets across daylight-saving transition',()=>{
  const items=[{...p,id:'one',published_at:'2026-10-24T21:30:00Z'},
    {...p,id:'two',published_at:'2026-10-25T21:30:00Z'},
    {...p,id:'three',published_at:'2026-10-25T22:30:00Z'}];
  const body=JSON.parse(createWorkspaceData({items})('/api/analytics/summary?from=2026-10-25&to=2026-10-25')).body;
  assert.equal(body.totalPosts,2);assert.deepEqual(body.postsByDay,[{date:'2026-10-25',posts:2,positive:0,neutral:0,negative:0}]);
});

test('missing source identity is not replaced with a fictitious platform source',()=>{
  const body=JSON.parse(createWorkspaceData({items:[{...p,source_name:'',url:'https://news.example/article/1'},
    {...p,id:'two',source_name:'',url:'https://news.example/article/2'},
    {...p,id:'three',platform:'youtube',source_name:'',url:'https://youtube.com/watch?v=unknown'}]})('/api/analytics/summary')).body;
  assert.equal(body.uniqueSources,1);
});

test('verified TypeSafe reconciliation bounds concurrent hashes and retains only matching rows',async()=>{
  const rows=Array.from({length:41},(_,i)=>({...p,id:'batch:'+i}));
  const real=bytes=>createHash('sha256').update(bytes).digest('hex');
  const records=Object.fromEntries(rows.map(item=>[item.id,{...a.assessments.one,
    content_sha256:real(JSON.stringify(Object.fromEntries(Object.entries(item).sort(([a],[b])=>a.localeCompare(b)))))}]));
  let running=0, peak=0;
  const checksum=async bytes=>{
    peak=Math.max(++running,peak);
    await new Promise(resolve=>setImmediate(resolve));
    running--;
    return real(bytes);
  };
  rows[17].text+=' updated';
  const verified=await analysisForArchive({...a,assessments:records},{items:rows,liveSequence:1},checksum);
  assert.equal(peak,16);
  assert.equal(Object.keys(verified.assessments).length,40);
  assert.equal(Object.hasOwn(verified.assessments,'batch:17'),false);
});

test('report blocks use period evidence, explicit quotations and publisher reach independently of views',()=>{
  const now=new Date('2026-12-09T09:00:00Z');
  const article={...p,published_at:'2026-12-09T07:00:00Z',text:'Речник ДСНС Іван Коваль зазначив: «Навчання з пожежогасіння завершено».',reach:100};
  const report=archiveReport({items:[article,{...article,id:'two',reach:80},{...article,id:'unrelated',text:'Новини економіки',views:1800,reach:null}]},
    null,{period:'24h',platform:'all',region:'all'},now);
  assert.deepEqual(report.recent,['one','two','unrelated']);
  assert.equal(report.daily_topics[0].topic,'fire');
  assert.equal(report.daily_topics[0].count,2);
  assert.equal(report.speakers[0].name,'Іван Коваль');
  assert.equal(report.speakers[0].count,2);
  assert.equal(report.statistics.media_mentions_lower_bound,2);
  assert.equal(report.statistics.reach_lower_bound,100);
  assert.equal(report.statistics.negative_percent,null);
});

test('raw rescue topics require actual rescue context while other subjects and verified topics remain unchanged',()=>{
  const cases=[
    ['recipe','Салат стає справжнім порятунком перед святковою вечерею.',null],
    ['metaphor','Цей рецепт врятував святковий вечір.',null],
    ['food','Ця порада допомогла врятувати котлету.',null],
    ['civilian','Перехожі врятували людину з річки.','rescue'],
    ['animal','Перехожі врятували кошеня з води.','rescue'],
    ['people','Порятунок трьох людей із крижаної води.','rescue'],
    ['operation','Рятувальні роботи біля річки завершено.','rescue'],
    ['official','ДСНС завершила операцію з порятунку.','rescue'],
    ['fire','У житловому будинку сталася пожежа.','fire'],
    ['weather','Паводок загрожує кільком селам.','weather'],
    ['prevention','Нагадаємо правила безпеки вдома.','prevention'],
  ];
  const selection={period:'24h',platform:'all',region:'all'},now=new Date('2026-10-30T12:00:00Z');
  for(const [id,text,topic] of cases){
    const row={...p,id,text,source_name:'Синтетичне медіа',origin:'general'};
    const report=archiveReport({items:[row]},null,selection,now);
    assert.deepEqual(report.daily_topics.map(t=>t.topic),topic?[topic]:[],id);
    assert.deepEqual(report.recent,[id]);assert.equal(report.statistics.posts,1);
  }
  const row={...p,text:'Перевірене повідомлення про проведену операцію.',origin:'general'};
  const analysis=structuredClone(a);analysis.assessments.one.assessments.topic.value='rescue';
  assert.equal(archiveReport({items:[row]},analysis,selection,now).daily_topics[0].topic,'rescue');
});

test('weekly fields distinguish explicit public correspondence, rebuttals, media tone and missing interaction counts',()=>{
  const items=[
    {...p,origin:'dsns',text:'ДСНС: отримано письмове звернення. Спростовуємо фейк.',likes:3},
    {...p,id:'video',platform:'youtube',source_name:'Канал ДСНС',text:'ДСНС про щорічне декларування: подано щорічну декларацію.'},
    {...p,id:'misc',text:'Фейк? Декларація?'}
  ];
  const r=archiveReport({items},a,{period:'all',platform:'all',region:'all'},new Date('2026-11-03T12:00:00Z'));
  assert.deepEqual(r.evidence.correspondence,['one']);
  assert.equal(r.statistics.official_rebuttals,1);
  assert.equal(r.statistics.declaration_mentions,1);
  // Publishing on the service's own RSS channel is not outside media coverage.
  assert.equal(r.statistics.negative_media,null);
  const editorial=archiveReport({items:[{...items[0],origin:'general'}]},a,
    {period:'all',platform:'all',region:'all'},new Date('2026-11-03T12:00:00Z'));
  assert.equal(editorial.statistics.negative_media,1);
  assert.equal(r.statistics.engagement,null);
  assert.equal(r.statistics.known_interactions,3);
  assert.deepEqual(r.statistics.video_channels,['Канал ДСНС']);
});

test('weekly reputation evidence excludes unrelated risks before applying its display limit',()=>{
  const now=new Date('2026-12-09T20:45:00Z');
  const cases=[
    ...Array.from({length:6},(_,i)=>({id:'unrelated:'+i,text:'ІЗОЛЬОВАНИЙ ТЕСТ: пожежа на іноземному нафтоскладі.',
      tone:'not_applicable',risk:'high',complaint:true,at:'2026-12-09T19:00:00Z'})),
    {id:'criticism',text:'ІЗОЛЬОВАНИЙ ТЕСТ: критика дій ДСНС.',tone:'negative',risk:'medium',complaint:false,at:'2026-12-09T18:00:00Z'},
    {id:'complaint',text:'ІЗОЛЬОВАНИЙ ТЕСТ: повідомлення про скаргу на реагування ДСНС.',tone:'neutral',risk:'low',complaint:true,at:'2026-12-09T17:00:00Z'},
    {id:'urgent',text:'ІЗОЛЬОВАНИЙ ТЕСТ: ДСНС евакуює людей із небезпечної зони.',tone:'neutral',risk:'high',complaint:false,at:'2026-12-09T16:00:00Z'},
    {id:'uncertain',text:'ІЗОЛЬОВАНИЙ ТЕСТ: непевна оцінка скарги.',tone:null,risk:'high',complaint:true,at:'2026-12-09T15:00:00Z'},
    {id:'older',text:'ІЗОЛЬОВАНИЙ ТЕСТ: попередній період.',tone:'negative',risk:'high',complaint:true,at:'2026-12-01T19:00:00Z'},
  ];
  const items=cases.map(c=>({...p,id:c.id,origin:'general',source_name:'Синтетичне джерело',text:c.text,published_at:c.at}));
  const analysis={assessments:Object.fromEntries(cases.map(c=>[c.id,{status:'completed',version:'argus-dsns-v1',
    assessments:{sentiment:{value:c.tone},risk:{value:c.risk},complaint:{value:c.complaint},critical:{value:true}}}]))};
  const r=archiveReport({items},analysis,{period:'7d',platform:'all',region:'all'},now);
  assert.deepEqual(r.evidence.informationRisks,cases.slice(0,5).map(c=>c.id));
  assert.deepEqual(r.evidence.reputationRisks,['criticism','complaint']);
  assert.equal(r.statistics.posts,10);assert.equal(r.statistics.assessed,10);
  assert.equal(r.generated_at,now.toISOString());
  assert.equal(r.filters.end-r.filters.start,7*86400);
});

test('one primary score can support several separate report sections',()=>{
  const record={...p,text:'Про це повідомила речниця ДСНС Анна Коваль. ДСНС отримала гуманітарну допомогу для впровадження інновацій. Рятувальники випробували датчики диму.'};
  const when=new Date('2026-11-03T12:00:00Z');
  const selection={period:'all',platform:'all',region:'all'};
  const r=archiveReport({items:[record]},a,selection,when);
  assert.deepEqual(r.evidence.partners,[record.id]);
  assert.deepEqual(r.evidence.innovation,[record.id]);
  assert.deepEqual(r.evidence.negative,[record.id]);
  assert.equal(r.speakers[0].name,'Анна Коваль');
  assert.equal(r.statistics.assessed,1);
  const denied=archiveReport({items:[{...p,text:'ДСНС не отримала гуманітарну допомогу.'}]},a,selection,when);
  assert.deepEqual(denied.evidence.partners,[]);
});

test('report includes newsroom social posts and international rescue evidence outside official accounts',()=>{
  const items=[
    {...p,id:'mention',platform:'instagram',source_id:'outlet',origin:'general',text:'ДСНС повідомила про навчання.'},
    {...p,id:'other',platform:'facebook',source_id:'outlet',origin:'general',text:'ДСНС повідомила про навчання.'},
    {...p,id:'donation',origin:'general',text:'Благодійний фонд передав пожежникам нове обладнання.'},
    {...p,id:'tech',origin:'general',text:'Вогнеборці випробували робот для гасіння пожеж.'}
  ];
  const sources=[{platform:'instagram',id:'outlet',references:[{kind:'verified_public_profile',owner_kind:'media'}]}];
  const report=archiveReport({items},null,{period:'all',platform:'all',region:'all'},new Date(),sources);
  assert.equal(report.statistics.media_mentions_lower_bound,1);
  assert.deepEqual(report.evidence.partners,['donation']);
  assert.deepEqual(report.evidence.innovation,['tech']);
  assert.equal(report.statistics.sentiment_classified,0);
});

test('daily and weekly report flags distinguish false, unknown and out-of-period assessments',()=>{
  const copy=structuredClone(a);
  copy.assessments.one.assessments.critical.value=false;
  copy.assessments.older=structuredClone(a.assessments.one);
  const snapshot={items:[p,{...p,id:'older',published_at:'2026-10-27T10:00:00Z'}]};
  const generate=period=>archiveReport(snapshot,copy,{period,platform:'all',region:'all',dsns:false},new Date('2026-10-30T12:00:00Z')).statistics;
  const daily=generate('24h'),weekly=generate('7d');
  assert.equal(daily.critical,0);
  assert.equal(weekly.critical,1);
  assert.equal(daily.resonance,null);
  assert.equal(weekly.resonance,null);
  assert.deepEqual(daily.flag_coverage,{critical:1,complaint:1,resonance:0,criticism:1});
  assert.deepEqual(weekly.flag_coverage,{critical:2,complaint:2,resonance:0,criticism:2});
});

test('DSNS criticism uses validated tone and keeps urgent threats, not-applicable and uncertain results distinct',()=>{
  const values=['not_applicable','not_applicable','negative','positive','neutral',null];
  const items=values.map((value,i)=>({...p,id:'tone:'+i}));
  items.push({...p,id:'unassessed'});
  const analysis={assessments:Object.fromEntries(values.map((value,i)=>['tone:'+i,{
    status:'completed',version:'argus-dsns-v1',assessments:{
      sentiment:{value,choice:value??'negative',confidence:value===null ? .6 : .99},
      critical:{value:i===0||i===5},complaint:{value:false},resonance:{value:false},
    }}]))};
  const stats=archiveReport({items,partial:true},analysis,{period:'all',platform:'all',region:'all'}).statistics;
  assert.equal(stats.critical,2);assert.equal(stats.criticism,1);assert.equal(stats.flag_coverage.criticism,5);
  assert.equal(stats.assessed,6);assert.equal(stats.sentiment_classified,3);
  assert.equal(stats.sentiment_not_applicable,2);assert.equal(stats.sentiment_unknown,1);
  assert.equal(stats.neutral,1);
  const notApplicable=archiveReport({items:items.slice(0,2),partial:true},analysis,{period:'all',platform:'all',region:'all'}).statistics;
  assert.equal(notApplicable.critical,1);assert.equal(notApplicable.criticism,0);
  assert.equal(notApplicable.flag_coverage.criticism,2);assert.equal(notApplicable.sentiment_classified,0);
  const uncertain=archiveReport({items:[items[5],items[6]]},analysis,{period:'all',platform:'all',region:'all'}).statistics;
  assert.equal(uncertain.criticism,null);assert.equal(uncertain.flag_coverage.criticism,0);
  assert.equal(uncertain.sentiment_unknown,1);assert.equal(uncertain.assessed,1);
});

test('general feed evidence enters both reports without an official mention or assessment',()=>{
  const items=[{...p,id:'media',platform:'facebook',origin:'general',text:'У місті сталася пожежа',published_at:'2026-12-09T07:00:00Z'},
    {...p,id:'press',platform:'rss',origin:'general',text:'Новини освіти',published_at:'2026-12-09T06:00:00Z'}];
  for(const period of ['24h','7d']){
    const result=archiveReport({items},null,{period,platform:'all',region:'all',dsns:false},new Date('2026-12-09T09:00:00Z'));
    assert.deepEqual(result.recent,['media','press']);
    assert.equal(result.daily_topics[0].post_id,'media');
    assert.equal(result.statistics.media_mentions_lower_bound,0);
    assert.equal(result.statistics.negative_percent,null);
  }
});


test('comment pages contribute distinct in-period comments for matching parent posts as lower bounds',async()=>{
  const now=new Date('2026-12-09T12:00:00Z'),stamp='2026-12-09T08:00:00Z';
  const items=[{...p,id:'one',identity_aliases:['old'],published_at:stamp},{...p,id:'two',published_at:stamp,comments:9}];
  const descriptor={platforms:['rss'],posts:['old','two'],first:stamp,last:stamp,sha256:'a'};
  const pages=[descriptor,{...descriptor,sha256:'b'},{...descriptor,posts:['absent'],sha256:'c'}];
  const comment=(id,post_id,published_at=stamp)=>({id,post_id,platform:'rss',published_at});
  const data=[comment('c1','old'),comment('c1','one'),comment('c2','one'),comment('c3','two'),comment('c4','one','2026-11-01T01:00:00Z'),{...comment('c5','old'),platform:'vk'}];
  const seen=[];
  const drive={readCommentsCatalog:async()=>({pages}),readCommentsPage:async desc=>{seen.push(desc.sha256);return data;}};
  const evidence=new Map();
  await readReportComments(drive,items,now,new AbortController().signal,evidence);
  assert.deepEqual(seen,['a','b']);
  const report=archiveReport({items},null,{period:'24h',platform:'all',region:'all'},now,[],evidence);
  assert.equal(report.platform_metrics.rss.comments.total,11);
  assert.equal(report.platform_metrics.rss.comments.lower_bound,true);
  assert.equal(report.statistics.known_interactions,11);
  assert.equal(report.statistics.engagement,null);
  assert.deepEqual({...report.observed_comments},{one:2});
});

test('both report periods count overlapping feed identities once',()=>{
  const now=new Date('2026-12-09T09:00:00Z');
  const row={...p,published_at:'2026-12-09T08:00:00Z',origin:'general',likes:3};
  for(const period of ['24h','7d']){
    const r=archiveReport({items:[row,{...row,origin:'dsns'}]},null,{period,platform:'all',region:'all',dsns:false},now);
    assert.equal(r.statistics.posts,1);
    assert.equal(r.statistics.known_interactions,3);
    assert.deepEqual(r.recent,[row.id]);
  }
});

test('both feeds, full and partial reports use the same identities and sentiment denominator',async()=>{
  const {workspaceReportInputs}=await import('./reports.mjs');
  const now=new Date('2026-10-30T12:00:00Z');
  const post=(id,extra={})=>({...p,origin:'general',id,observed_at:'2026-10-30T11:00:00Z',...extra});
  const first=post('old',{identity_aliases:['alias-a']});
  const other=post('other',{identity_aliases:['alias-b']});
  const final=post('final',{identity_aliases:['alias-a','alias-b'],origin:'dsns',observed_at:'2026-10-30T11:30:00Z'});
  const items=[first,other,final,other,post('positive'),post('neutral'),post('unmarked',{origin:null}),
    post('unclear'),post('unrelated'),post('other-platform',{platform:'facebook',identity_aliases:['alias-a']}),
    post('sample',{sample:true,identity_aliases:['positive','neutral']}),post(''),post('future',{published_at:'2099-01-01T00:00:00Z'})];
  const snapshot={items}, before=JSON.stringify(items);
  const score=value=>({status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value}}});
  const analysis={assessments:{old:score('positive'),final:score('negative'),positive:score('positive'),
    neutral:score('neutral'),unclear:score(['neutral']),unrelated:score('not_applicable')}};
  const stale={summaries:{'["","","",""]':{totalPosts:9,postsByDay:[{date:'2026-10-30',posts:9}],
    undatedPosts:0,platformBreakdown:[{platform:'rss',count:9}]}}};
  const response=createWorkspaceData(snapshot,analysis,[],stale);
  const read=path=>JSON.parse(response(path)).body;
  const api='/api/analytics/summary';
  assert.equal(read(api+'?origin=general').totalPosts,5);
  assert.equal(read(api+'?origin=general&includeUnmarked=1').totalPosts,6);
  assert.equal(read('/api/posts?origin=general').posts.length,6);
  assert.equal(read(api+'?origin=dsns').totalPosts,1);
  assert.equal(read('/api/posts?origin=dsns').posts[0].id,'final');
  const summary=read(api);
  assert.equal(summary.totalPosts,7);
  assert.equal(summary.postsByDay[0].posts,7);
  assert.equal(summary.platformBreakdown.reduce((n,p)=>n+p.count,0),7);
  assert.deepEqual(summary.sentiment,{positive:1,neutral:1,negative:1});
  assert.equal(summary.ai.sentimentClassified,3);
  assert.equal(summary.ai.sentimentUnclassified,4);
  assert.deepEqual([summary.ai.unassessed,summary.ai.sentimentUncertain,summary.ai.sentimentNotApplicable],[2,1,1]);
  const load=workspaceReportInputs({readArchive:async()=>null,readVerifiedBase:async()=>({items:items.slice(0,2)}),
    readRecentFeed:async()=>({items:items.slice(2)}),readAnalysis:async()=>analysis},()=>assert.fail('logout'));
  const partial=await load(()=>({}),true);
  for(const input of [snapshot,partial.snapshot])for(const period of ['24h','7d']){
    const r=archiveReport(input,analysis,{period,platform:'all',region:'all'},now);
    const s=r.statistics;
    assert.equal(s.posts,7);
    assert.deepEqual(s.origins,{general:5,dsns:1,unknown:1});
    assert.deepEqual([s.positive,s.neutral,s.negative,s.sentiment_unclassified],[1,1,1,4]);
    assert.equal(s.posts,s.positive+s.neutral+s.negative+s.sentiment_unclassified);
    assert.equal(s.sentiment_unclassified,s.unassessed+s.sentiment_not_applicable+s.sentiment_unknown);
    assert.equal(s.negative_percent,33.3);
    assert.equal(r.platforms.reduce((n,p)=>n+p.posts,0),s.posts);
    assert.deepEqual(r.evidence.negative,['final']);
    const offline=archiveReport(input,null,{period,platform:'all',region:'all'},now).statistics;
    assert.equal(offline.posts,7);assert.equal(offline.sentiment_unclassified,7);assert.equal(offline.negative_percent,null);
  }
  assert.equal(JSON.stringify(items),before);
});

test('a replaced alias cannot bring an old score or out-of-period post into the current selection',async()=>{
  const now=new Date('2026-10-30T12:00:00Z');
  const previous={...p,identity_aliases:['alias']}, current={...p,id:'new',identity_aliases:['alias']};
  const items=[previous,current], selection={period:'24h',platform:'all',region:'all'};
  const report=()=>archiveReport({items},a,selection,now);
  assert.equal(report().statistics.posts,1);assert.equal(report().statistics.assessed,0);
  const evidence=new Map(), stamp=p.published_at;
  const descriptor={platforms:['rss'],posts:['one','new'],first:stamp,last:stamp,sha256:'a'};
  await readReportComments({readCommentsCatalog:async()=>({pages:[descriptor]}),
    readCommentsPage:async()=>['one','new'].map(post_id=>({post_id,id:'c',platform:'rss',published_at:stamp}))},
    items,now,new AbortController().signal,evidence);
  assert.equal(evidence.get('new').size,1);
  assert.equal(evidence.has('one'),false);
  current.published_at='2026-10-28T11:00:00Z';
  assert.equal(report().statistics.posts,0);
});

test('a partial score refresh keeps verified values only for the same snapshot',async()=>{
  const {workspaceReportInputs}=await import('./reports.mjs');
  const snapshot={items:[p],snapshot_sha256:a.snapshot_sha256};
  const read=workspaceReportInputs({readArchive:async()=>snapshot,readAnalysis:async()=>({assessments:{},incomplete:true})},()=>{});
  const prior=await read(()=>({snapshot,analysis:a}),true);
  assert.match(prior.warning,/частину/);
  assert.equal(prior.analysis.assessments.one,a.assessments.one);
  assert.equal((await read(()=>({snapshot:{...snapshot},analysis:a}),true)).analysis.assessments.one,undefined);
});

test('local text tone and verified attitudes toward DSNS never substitute for each other',()=>{
  const news={...p,id:'news',origin:'general',text:'Верховна Рада України ухвалила закон про внесення змін до бюджету.'};
  const tragic={...p,id:'tragic',origin:'dsns',text:'Внаслідок пожежі загинули двоє людей. Рятувальники ліквідували пожежу.'};
  const praise={...p,id:'praise',origin:'general',text:'Дуже дякую за чудову роботу! Ви найкращі!'};
  const items=[news,tragic,praise,{...praise,id:'duplicate',identity_aliases:['praise']},
    {...p,id:'empty',text:''},{...p,id:'short',text:'Коротко'},
    {...p,id:'url',text:'https://example.org/дані'},{...p,id:'other',text:'No Cyrillic text here'},
    {...p,id:'sample',text:praise.text,sample:true}];
  const expected={positive:1,neutral:3,negative:1,unclassified:2,estimated:2};
  const score={status:'completed',version:'argus-dsns-v1',assessments:{sentiment:{value:'neutral'}}};
  for(const analysis of [null,{assessments:{tragic:score}}]){
    const read=createWorkspaceData({items},analysis);
    const all=JSON.parse(read('/api/analytics/summary')).body;
    assert.deepEqual(all.postTone,expected);
    assert.equal(all.totalPosts,7);
    assert.deepEqual(all.sentiment,{positive:0,neutral:analysis?1:0,negative:0});
    assert.deepEqual(JSON.parse(read('/api/analytics/summary?origin=dsns')).body.postTone,
      {positive:0,neutral:0,negative:1,unclassified:0});
    for(const period of ['24h','7d']){
      const r=archiveReport({items},analysis,{period,platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
      assert.deepEqual(r.statistics.post_tone,expected);
      assert.equal(r.statistics.criticism,analysis?0:null);
      assert.equal(r.statistics.negative,0);
      assert.equal(r.statistics.assessed,analysis?1:0);
      assert.deepEqual(r.evidence.negative,[]);
      assert.deepEqual(r.evidence.reputationRisks,[]);
    }
  }
  news.text=praise.text;
  const updated=JSON.parse(createWorkspaceData({items:[news]})('/api/analytics/summary')).body;
  assert.equal(updated.postTone.positive,1);
  assert.equal(updated.sentiment.positive,0);
});
