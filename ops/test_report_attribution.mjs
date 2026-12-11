import test from 'node:test';
import assert from 'node:assert/strict';
import {archiveReport} from '../frontend/cloud/archive-report.mjs';
import {workspaceReportInputs} from '../frontend/cloud/reports.mjs';

const now=new Date('2026-12-10T12:00:00Z');
const post=(id,extra={})=>({id,platform:'telegram',origin:'general',published_at:'2026-12-10T09:00:00Z',
  text:'ДСНС повідомила про навчання.',files:[],...extra});
const report=(items,sources=[],period='24h')=>archiveReport({items},null,
  {period,platform:'all',region:'all',dsns:false},now,sources);

test('count each identity in one feed at the selected cutoff and distinguish unmarked posts',()=>{
  const rows=[post('general'),post('duplicate'),post('duplicate',{origin:'dsns'}),
    post('legacy',{origin:null}),post('unrecognized',{origin:'test'}),
    post('earlier',{published_at:'2026-12-07T12:00:00Z',origin:'dsns'}),
    post('old',{published_at:'2026-12-01T12:00:00Z'}),post('future',{published_at:'2026-12-11T12:00:00Z'}),
    post('sample',{sample:true})];
  for(const [period,n] of [['24h',1],['7d',2]]){
    const s=report(rows,[],period).statistics;
    assert.deepEqual(s.origins,{general:1,dsns:n,unknown:2});
    assert.equal(s.posts,n+3);
  }
});

test('count newsroom mentions from explicit archive categories or exact same-platform registry identities',()=>{
  const source={platform:'telegram',id:'registered',url:'https://t.me/outlet',
    references:[{kind:'verified_public_profile',owner_kind:'media'}]};
  const rows=[
    post('byId',{source_id:source.id}), post('byURL',{source_url:source.url}),
    post('archived',{category:' ЗМІ '}),post('known',{source_id:'known'}),
    post('different',{platform:'facebook',source_url:source.url}),
    post('differentId',{source_id:'other',source_url:source.url}),
    post('lookalike',{source_name:source.id,url:source.url}),
    post('query',{source_id:source.id,source_match:'search_query_only'}),
    post('noMention',{category:'медіа',text:'Новини економіки.'}),
    post('sample',{category:'media',sample:true}),
  ];
  const sources=[source,{platform:'telegram',id:'known',category:' Медіа '}];
  const before=JSON.stringify({rows,sources});
  for(const period of ['24h','7d']){
    const r=report(rows,sources,period);
    assert.equal(r.statistics.media_mentions_lower_bound,4);
    assert.equal(r.statistics.media_articles,5);
    assert.equal(r.statistics.sentiment_classified,0);
    assert.ok(!JSON.stringify(r).includes(source.url));
  }
  assert.equal(JSON.stringify({rows,sources}),before);
});

test('ambiguous addresses and verified non-media profiles cannot become outlets',()=>{
  const url='https://t.me/news';
  const sources=[{id:'a',platform:'telegram',url,category:'media'},
    {id:'b',platform:'telegram',url,references:[{kind:'verified_public_profile',owner_kind:'agency'}]}];
  const r=report([post('ambiguous',{source_url:url}),post('agency',{source_id:'b',category:'ЗМІ'}),
    post('other',{source_url:url+'/extra'}),post('unknown')],sources);
  assert.equal(r.statistics.media_articles,0);
  assert.equal(r.statistics.media_mentions_lower_bound,0);
});

test('extract all explicitly attributed speakers, at most once per role per post',()=>{
  const title='Міністр внутрішніх справ Іван Коваль повідомив про подію.';
  const quote='Про це заявила речниця ДСНС України Олена Кравчук.';
  const rows=[post('both',{title,text:title+' '+quote+' '+quote,reach:120}),
    post('other',{origin:'dsns',text:'Речниця ДСНС Олена Кравчук підкреслила важливість навчань.',reach:90}),
    post('archive',{text:quote,published_at:'2026-12-06T12:00:00Z'})];
  const daily=report(rows).speakers;
  assert.equal(daily.length,2);
  assert.deepEqual(daily[0],{role:'Міністр внутрішніх справ',name:'Іван Коваль',count:1,
    ids:['both'],reach_lower_bound:120});
  assert.deepEqual(daily[1],{role:'речниця ДСНС',name:'Олена Кравчук',count:2,
    ids:['both','other'],reach_lower_bound:120});
  assert.equal(report(rows,[],'7d').speakers[0].count,3);
});

test('regional speakers stay separate from central leadership and repeated mentions',()=>{
  const rows=[
    post('one',{text:'Начальник ГУ ДСНС у Харківській області Іван Коваль повідомив про навчання.'}),
    post('two',{text:'Зазначив начальник Головного управління ДСНС України в Харківській області Іван Коваль.'}),
    post('three',{text:'Речниця ГУ ДСНС України в м. Києві Олена Кравчук пояснила зміни.'}),
    post('four',{text:'Речниця ГУ ДСНС у Львівській обл. Анна Рибак зазначила це.'}),
    post('five',{text:'Речниця ДСНС у Черкаській області Анна Рибак зазначила це.'}),
  ];
  const speakers=report(rows).speakers;
  assert.equal(speakers.length,4);
  assert.equal(speakers[0].count,2);
  assert.ok(speakers.every(s=>/ДСНС(?: України)? [ув] /u.test(s.role)));
});

test('a colon must introduce a complete quotation by the named official',()=>{
  const title='Голова ДСНС України Іван Коваль';
  for(const quote of ['«Сьогодні розпочали навчання»','“Сьогодні відкрили центр”','"Дякуємо волонтерам"']){
    const text=title+': '+quote;
    assert.deepEqual(report([post('q',{title:text,text})]).speakers,
      [{role:'Голова ДСНС',name:'Іван Коваль',count:1,ids:['q'],reach_lower_bound:null}]);
  }
  const quoted=title+': «Сьогодні відкрили центр»';
  const invalid=[title+': пресконференція',title+': «  »',title+': «Сьогодні відкрили центр',
    title+' «Сьогодні відкрили центр»','Не '+quoted,'Екс-'+quoted,'Екс‑'+quoted,'Екс '+quoted,'Колишній '+quoted,
    'Не повідомив '+quoted,'Т.в.о. '+quoted,
    'Голова ДСНС України у Львівській області Іван Коваль: «Сьогодні відкрили центр»'];
  for(const text of invalid)assert.deepEqual(report([post('q',{text})]).speakers,[],text);
  assert.deepEqual(report([post('q',{title:title+':',text:'«Сьогодні відкрили центр»'})]).speakers,[]);
  const regional='Речниця ДСНС у Львівській області Анна Рибак: «Запрошуємо на навчання»';
  assert.equal(report([post('q',{text:regional})]).speakers[0].role,'Речниця ДСНС у Львівській області');
});

test('recognize explicit speech verbs in either order and reject negation',()=>{
  for(const [role,name,verbs] of [
    ['Заступник міністра внутрішніх справ','Іван Коваль',['поінформував','відзначив','закликав']],
    ['Заступниця міністра внутрішніх справ','Анна Рибак',['поінформувала','відзначила','закликала']],
  ])for(const verb of verbs){
    const speaker=role+' України '+name;
    const both=[speaker+' '+verb+' громаду.', 'Про це '+verb+' '+speaker+'.'];
    const rows=both.map((text,i)=>post(String(i),{text}));
    assert.deepEqual(report(rows).speakers.map(s=>[s.role,s.name,s.count]),[[role,name,2]],verb);
    for(const text of [speaker+' не '+verb+' громаду.','Не '+verb+' '+speaker+'.'])
      assert.deepEqual(report([post('n',{text})]).speakers,[],text);
  }
});

test('police leadership aliases share one role while acting leadership stays separate',()=>{
  const rows=['Голова Національної поліції України','Голова Нацполіції','Голова НПУ',
    'т.в.о. голови Національної поліції України','т. в. о. голови НПУ'].map((office,i)=>
    post(String(i),{text:office+' Іван Коваль закликав допомогти громаді.'}));
  assert.deepEqual(report(rows).speakers.map(s=>[s.role,s.count]),[['Голова НПУ',3],['т.в.о. голови НПУ',2]]);
});

test('reject unconnected names, negation, former officials and split-field attribution',()=>{
  const rows=['Речниця ДСНС Олена Кравчук взяла участь у зустрічі.',
    'Колишня речниця ДСНС Олена Кравчук зазначила це.',
    'Не повідомив голова ДСНС Іван Коваль.',
    'Речниця ДСНС Олена Кравчук не заявляла про це.',
    'Про це заявила речниця ДСНС у коментарі.',
    'Про це повідомила речниця ДСНС України Олена.',
    'Про це повідомив екс-голова ДСНС Іван Коваль.',
    'Лише речник пожежної команди Іван Коваль пояснив умови.'].map((text,i)=>post(String(i),{text}));
  rows.push(post('separate',{title:'Голова ДСНС Іван Коваль',text:'Повідомив про навчання.'}));
  assert.deepEqual(report(rows).speakers,[]);
});

const score=(value,updated_at)=>({status:'completed',version:'argus-dsns-v1',updated_at,
  content_sha256:'b'.repeat(64),assessments:{sentiment:{value},topic:{value:'fire'}}});
const previous='2026-12-10T09:01:00Z', latest='2026-12-10T09:02:00Z';
const full={items:[post('a'),post('b'),post('c')],snapshot_sha256:'a'.repeat(64)};
const cached={snapshot_sha256:full.snapshot_sha256,updated_at:latest,assessments:{
  a:score('positive',latest),b:score('neutral',latest),c:score('negative',previous)}};
const progress={snapshot_sha256:full.snapshot_sha256,updated_at:previous,assessments:{
  b:score('negative',previous),c:score('positive',latest)}};
const failed=async(_snapshot,{onVerified})=>{onVerified(progress);throw new Error('partial read');};
function load(readAnalysis,snapshot=full,analysis=cached){
  const reader=workspaceReportInputs({readArchive:async()=>snapshot,readAnalysis},()=>{});
  return reader(()=>({snapshot:full,analysis}),true,null,new AbortController().signal,now);
}

test('failed score refresh preserves verified same-snapshot evidence and newest per-row revisions',async()=>{
  const before=JSON.stringify({cached,progress});
  const inputs=await load(failed);
  assert.match(inputs.warning,/частину/);
  assert.equal(inputs.analysis.updated_at,latest);
  for(const period of ['24h','7d']){
    const r=archiveReport(full,inputs.analysis,{period,platform:'all',region:'all'},now);
    assert.deepEqual([r.statistics.assessed,r.statistics.positive,r.statistics.neutral,r.statistics.negative],[3,2,1,0]);
    assert.equal(r.topics[0].count,3);
  }
  assert.equal(JSON.stringify({cached,progress}),before);
});

test('successful replacement, failed changed snapshot and authentication errors never resurrect ratings',async()=>{
  assert.equal((await load(async()=>null)).analysis,null);
  assert.equal((await load(async()=>progress)).analysis,progress);
  for(const snapshot of [{...full},{...full,partial:true},{...full,live_degraded:'failure'}]){
    const inputs=await load(failed,snapshot);
    assert.ok(!inputs.analysis.assessments.a);
  }
  assert.equal((await load(failed,full,{...cached,snapshot_sha256:'d'.repeat(64)})).analysis,progress);
  for(const status of [401,403]){
    await assert.rejects(load(async()=>{throw Object.assign(new Error('unauthorized'),{status});}),{status});
  }
});

test('registered newsroom profiles require the right platform and exact publisher',()=>{
  const source={id:'regional',platform:'telegram',url:'https://t.me/suspilneternopil'};
  const sample=post('a',{source_id:source.id,source_url:source.url});
  assert.equal(report([sample],[source]).statistics.media_mentions_lower_bound,1);
  assert.equal(report([sample],[]).statistics.media_mentions_lower_bound,0);
  assert.equal(report([sample],[{...source,url:source.url+'_copy'}]).statistics.media_mentions_lower_bound,0);
  assert.equal(report([sample],[{...source,platform:'threads'}]).statistics.media_mentions_lower_bound,0);
  assert.equal(report([post('region',{category:'regional_media'})]).statistics.media_mentions_lower_bound,1);
});

test('only attributed broadcasts and verifiable institutional corrections are included',()=>{
  const source={id:'notice',platform:'telegram',url:'https://t.me/centercounteringdisinformation'};
  const correction=post('a',{source_id:source.id,source_url:source.url,
    text:'Російські медіа поширили чутку про ДСНС. Ця інформація не відповідає дійсності.'});
  const statement=post('b',{text:'Про це повідомила в ефірі телемарафону речниця ДСНС України Анна Коваль.'});
  const verified=report([correction,statement],[source]);
  assert.equal(verified.statistics.official_rebuttals,1);
  assert.deepEqual(verified.evidence.officialCorrections,['a']);
  assert.deepEqual(verified.speakers.map(x=>x.name),['Анна Коваль']);
  for(const overrides of [{source_url:source.url+'_copy'},{source_match:'search_query_only'},{platform:'threads'},{text:'ДСНС запитує, це фейк?'}])
    assert.equal(report([{...correction,...overrides}],[source]).statistics.official_rebuttals,0);
});

test('new regional newsrooms and public rebuttals require the registered channel',()=>{
  for(const name of ['suspilnechernihiv','ternopoliany_te_ua','spravdi']){
    const source={id:'profile',platform:'telegram',url:'https://t.me/'+name};
    const row=post('item',{source_id:source.id,source_url:source.url,
      text:'Ворожі медіа поширили чутку про ДСНС. Спростовуємо фейк.'});
    const good=report([row],[source]);
    assert.equal(good.statistics.media_mentions_lower_bound,name==='spravdi'?0:1);
    assert.deepEqual(good.evidence.officialCorrections,name==='spravdi'?['item']:[]);
    for(const bad of [{source_url:source.url+'2'},{source_match:'search_query_only'},{source_id:'unverified'}]){
      const other=report([{...row,...bad}],[source]);
      assert.equal(other.statistics.media_mentions_lower_bound,0);
      assert.equal(other.statistics.official_rebuttals,0);
    }
  }
});

test('a counted equipment list can document robot use, but only with its own rescue context',()=>{
  const crew='Вогонь гасили понад 15 вогнеборців.';
  const list='Залучили п’ять одиниць техніки та пожежного робота.';
  for(const text of [crew+' '+list,'До гасіння залучили 6 одиниць техніки та пожежного робота.',
    'За даними ДСНС області, вогонь гасили 12 рятувальників. '+list,
    '«До гасіння залучили сім одиниць техніки та пожежного робота», – зазначили рятувальники.']){
    const row=post('item',{text});
    assert.deepEqual(report([row]).evidence.innovation,['item'],text);
    assert.deepEqual(report([row],[],'7d').evidence.innovation,['item']);
  }
  for(const text of [list,crew+'\n'+list,crew+' Інша подія. '+list,crew+' '+list.replace('.','?'),
    crew+' '+list.replace('та ','та макет '),crew+' '+list.replace('та ','та очікують '),
    'До гасіння не залучили сім одиниць техніки та пожежного робота.',
    'До гасіння залучили сім одиниць техніки та пожежного робота лише планують використати.']){
    assert.deepEqual(report([post('item',{text,title:crew})]).evidence.innovation,[],text);
  }
});
