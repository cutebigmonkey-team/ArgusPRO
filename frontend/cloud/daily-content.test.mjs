import assert from 'node:assert/strict';
import test from 'node:test';
import {archiveReport} from './archive-report.mjs';
import {dailyView} from './daily-content.mjs';
import {publicSources} from './daily-sources.mjs';

const selection={period:'24h',platform:'all',region:'all',dsns:false};
const anchor=publicSources.find(p=>p.event&&p.url.includes('t.me/'));
const wire={id:'source',platform:'telegram',origin:'general',url:anchor.url,published_at:anchor.published_at,
  text:'Рятувальники загасили пожежу у місті.'};
const time=new Date(anchor.published_at);
const generate=(items,now=time,filters={},state={},analysis=null)=>
  archiveReport({items,...state},analysis,{...selection,...filters},now);
const rejected={assessments:{source:{status:'completed',version:'argus-dsns-v1',assessments:{relevance:{value:false}}}}};

test('public notes need a real matching URL, complete coverage and the correct selection',()=>{
  for(const r of [generate([]),generate([{...wire,url:'https://example.org/wire'}]),
    generate([{...wire,sample:true}]),generate([{...wire,source_match:'search_query_only'}]),
    generate([wire],time,{platform:'telegram'}),generate([wire],time,{}, {partial:true}),
    generate([wire],time,{}, {live_degraded:true}),generate([wire],time,{}, {},rejected)]){
    assert.deepEqual(r.daily.references,[]);
  }
  assert.deepEqual(generate([wire],time,{}, {},rejected).daily.events,[]);
  assert.equal(generate([wire],time,{period:'7d'}).daily,undefined);
});
test('each citation expires separately, with no changes to totals or TypeSafe examples',()=>{
  const snapshot=structuredClone(wire);
  const report=generate([wire,wire]);
  const items=new Map([[wire.id,wire]]);
  const shown=dailyView(report,items);
  assert.equal(report.statistics.posts,1);
  assert.equal(report.statistics.assessed,0);
  assert.equal(report.statistics.sentiment_classified,0);
  assert.deepEqual(report.evidence.partners,[]);
  assert.equal(shown.evidence.partners.length,2);
  assert.equal(shown.daily.events.length,5);
  assert.equal(shown.daily.speakers.length,4);
  assert.deepEqual(wire,snapshot);
  assert.equal(items.get(wire.id),wire);
  const sunset=generate([wire],new Date(+time+86400000));
  assert.deepEqual(sunset.daily.references.map(r=>r.id),[wire.id]);
  const next=generate([wire],new Date(+time+86400001));
  assert.deepEqual(next.daily.references,[]);
  assert.deepEqual(next.daily.events,[]);
});
test('fresh general and service events and attributed speakers do not require a prior hand-picked bulletin',()=>{
  const named={...wire,id:'named',published_at:'2031-01-02T10:03:00Z',url:'https://example.org/1',
    text:'Ковельський міський голова Петро Коваленко подякував рятувальникам ДСНС за гасіння пожежі у Ковелі.'};
  const official={...named,id:'official',origin:'dsns',url:'https://example.org/2',
    text:'У Вінниці завершено пошукові роботи. Рятувальники допомогли жителям.'};
  const report=generate([named,official,{...named,id:'future',published_at:'2031-01-02T14:03:00Z'}],new Date('2031-01-02T12:00:00Z'));
  assert.equal(report.statistics.posts,2);
  assert.deepEqual(report.daily.references,[]);
  assert.deepEqual(report.daily.events.map(r=>r.id).sort(),['named','official']);
  assert.deepEqual(report.daily.speakers.map(r=>r.name),['Петро Коваленко']);
});

test('dated first-party notices are distinct from named speakers and event evidence',()=>{
  const unit={...wire,origin:'dsns',source_name:'ГУ ДСНС у Львівській області',url:'https://example.org/notice',
    text:'ДСНС нагадує жителям громади про зміни у графіку прийому громадян.'};
  const copy={...unit,id:'copy',source_name:'Інший підрозділ',url:'https://example.org/copy',
    published_at:new Date(+time-60000).toISOString()};
  assert.deepEqual(generate([copy,unit]).daily.statements,[unit.id]);
  for(const variant of [{origin:'general'},{sample:true},{source_match:'search_query_only'},
    {capture_mode:'search_preview'},{url:'javascript:alert(1)'},{source_name:''},
    {published_at:new Date(+time+60000).toISOString()},{published_at:new Date(+time-86460000).toISOString()}]){
    assert.deepEqual(generate([{...unit,...variant}]).daily.statements,[]);
  }
  assert.deepEqual(generate([unit],time,{}, {},rejected).daily.statements,[]);
  const event={...unit,text:'У Львові рятувальники загасили пожежу на складі.'};
  const result=generate([event]).daily;
  assert.equal(result.events[0].id,unit.id);
  assert.deepEqual(result.statements,[]);
  const speaker={...copy,text:'Речниця ДСНС України Анна Коваль повідомила про роботу рятувальників.'};
  const named=generate([speaker,unit]).daily;
  assert.equal(named.speakers[0].name,'Анна Коваль');
  assert.deepEqual(named.statements,[]);
});
