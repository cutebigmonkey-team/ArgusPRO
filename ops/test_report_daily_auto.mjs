import assert from 'node:assert/strict';
import test from 'node:test';
import {archiveReport,innovationQuote,partnerDelivery} from '../frontend/cloud/archive-report.mjs';

const post=(text,fields={})=>({id:'rss:1',platform:'rss',origin:'general',text,
  url:'https://example.org/1',published_at:'2026-12-10T09:00:00Z',...fields});
const report=(item,analysis=null)=>archiveReport({items:[item]},analysis,
  {platform:'all',region:'all',period:'24h'},new Date('2026-12-10T15:00:00Z'));
const score=relevance=>({assessments:{'rss:1':{status:'completed',version:'argus-dsns-v1',
  assessments:{topic:{value:'innovation'},relevance:{value:relevance}}}}});

test('a completed charity receipt distinguishes the equipment from the donor name',()=>{
  const recipient='Рятувальники Львівщини',delivered='автомобіль для евакуації';
  for(const donor of ['італійської благодійної організації Help People','благодійної організації «Порятунок»']){
    for(const quote of [recipient+' отримали '+delivered+' від '+donor+'.',
      ...['-','—','–'].map(dash=>recipient+' отримали чергову допомогу від '+donor+' '+dash+' '+delivered+'.')]){
      const p=post('Огляд. '+quote+' Це вже третя передача.');
      assert.deepEqual(partnerDelivery(p),{quote,donor,recipient,delivered});
      assert.deepEqual(report(p).evidence.partners,[p.id]);
      assert.deepEqual(report(post(quote.replace('отримали','не отримали'))).evidence.partners,[]);
      assert.deepEqual(report(post(quote.replace('отримали','отримають'))).evidence.partners,[]);
    }
  }
});

test('daily technology cards cite civil search, inspection and alert capabilities without inventing a score',()=>{
  for(const [quote,origin] of [
    ['Пожежники обстежили будинок за допомогою тепловізора.','general'],
    ['У місті вогнеборці обстежили будинок за допомогою дрона з тепловізором.','general'],
    ['Рятувальники за допомогою тепловізійної камери знайшли трьох людей.','general'],
    ['Застосунок «цеПогода» попереджає про небезпечні та стихійні метеорологічні явища.','dsns'],
    ['ДСНС нагадала, що офіційний застосунок інформує про небезпечні погодні явища.','general'],
    ['Мобільний застосунок 112 Ukraine отримав важливі оновлення.','dsns'],
    ['Dron pomógł odnaleźć zaginionego turystę.','general'],
    ['Operatorzy strażackiego drona namierzyli miejsce, gdzie był zaginiony.','general'],
  ]){
    const p=post('Огляд. '+quote+' Джерело вказано.',{origin});
    const r=report(p);
    assert.equal(innovationQuote(p),quote);
    assert.deepEqual(r.evidence.innovation,[p.id]);
    assert.equal(r.statistics.assessed,0);
    assert.deepEqual(report(p,score(false)).evidence.innovation,[]);
    assert.deepEqual(report({...p,published_at:'2026-12-07T09:00:00Z'}).evidence.innovation,[]);
  }
});

test('avoid indirect, disputed or unrelated technical examples even with a topic label',()=>{
  for(const text of [
    'Пожежники не обстежили будинок за допомогою тепловізора.',
    'Рятувальники обстежили будинок. За допомогою тепловізора оглянули труби.',
    'Рятувальники придбали тепловізор.',
    'Пожежники відвідали школу, а діти за допомогою тепловізора виявили людину.',
    'Dron pomógł odnaleźć zaginione zabawki.',
    'Застосунок інформує про небезпечні погодні явища.',
    'ДСНС не підтвердила, що застосунок інформує про небезпечні погодні явища.',
    'ДСНС планує оновити застосунок 112 Ukraine.',
    'Czy dron pomógł odnaleźć zaginionego turystę?',
    'Dron nie pomógł odnaleźć zaginionego turystę.',
  ]){
    const p=post(text);
    assert.equal(innovationQuote(p),undefined,text);
    for(const analysis of [null,score(true)])assert.deepEqual(report(p,analysis).evidence.innovation,[],text);
  }
});

test('direct public feedback stays distinct from model scores and unsupported sentiment',()=>{
  const praise='Міський голова подякував рятувальникам ДСНС за допомогу.';
  const criticism='Мешканці подали скаргу на дії працівників ДСНС.';
  for(const [quote,key] of [[praise,'publicThanks'],[criticism,'publicComplaints']]){
    const row=post(quote);
    const r=report(row);
    assert.deepEqual(r.evidence[key],[row.id]);
    assert.equal(r.statistics.sentiment_classified,0);
    assert.equal(r.statistics.negative_percent,null);
    for(const field of ['search_query_only','search_preview']){
      assert.deepEqual(report({...row,source_match:field,capture_mode:field}).evidence[key],[]);
    }
    const assessed=score(true);
    assessed.assessments[row.id].assessments.sentiment={value:'neutral'};
    assert.deepEqual(report(row,assessed).evidence[key],[]);
    assert.deepEqual(report(row,score(false)).evidence[key],[]);
  }
  for(const text of [praise+' '+criticism,'ДСНС подякувала волонтерам.',
    'Міський голова не подякував рятувальникам ДСНС.', 'Мешканці подали скаргу на роботу ДСНС?',
    'Мешканці планують подати скаргу на роботу ДСНС.', 'ДСНС повідомила, що люди скаржаться на ремонт доріг.']){
    const e=report(post(text)).evidence;
    assert.deepEqual([...e.publicThanks,...e.publicComplaints],[],text);
  }
});

test('keep real sources ahead of metadata, detect targeted press requests and named regional statements',()=>{
  const rows=Array.from({length:12},(_,i)=>post('',{id:'m'+i,processing_status:'metadata_only',origin:'dsns'}));
  rows.push(post('Огляд економіки.',{id:'news'}),post('Про це Суспільному повідомив речник ДСНС Іван Коваль.',{id:'source'}),
    post('Про це розповіла Суспільному Чернігів речниця ГУ ДСНС у Чернігівській області Олена Коваль.',{id:'speaker'}),
    post('Редакція надіслала запити до ДСНС та міської ради.',{id:'letters'}),
    post('Журналісти не направили запит до ГУ ДСНС.',{id:'negated'}),
    post('ДСНС повідомила про навчання. Редакція надіслала запит до міської ради.',{id:'other'}));
  const r=archiveReport({items:rows},null,{period:'7d',platform:'all',region:'all'},new Date('2026-12-10T12:00:00Z'));
  assert.equal(r.statistics.posts,18);
  assert.deepEqual(r.evidence.correspondence,['letters']);
  assert.equal(r.recent.length,6);
  assert.equal(r.recent.at(-1),'news');
  assert.ok(r.speakers.some(s=>s.name==='Олена Коваль'));
  assert.deepEqual(report(post('Про це розповіла Суспільному колишня речниця ДСНС Олена Коваль.')).speakers,[]);
});
