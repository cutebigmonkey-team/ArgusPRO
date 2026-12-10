import assert from 'node:assert/strict';
import test from 'node:test';
import {archiveReport,partnerDelivery,innovationQuote} from '../frontend/cloud/archive-report.mjs';
import {fillReport} from '../frontend/cloud/reports.mjs';

const post=(text,fields={})=>({id:'rss:1',platform:'rss',origin:'general',text,
  url:'https://example.org/1',published_at:'2026-12-10T09:00:00Z',...fields});
const report=(items,analysis=null)=>archiveReport({items},analysis,
  {platform:'all',region:'all',period:'24h'},new Date('2026-12-10T15:00:00Z'));
const score=(topic,relevance=true)=>({assessments:{'rss:1':{status:'completed',version:'argus-dsns-v1',
  assessments:{topic:{value:topic},relevance:{value:relevance}}}}});
const direct='Партнери з Німеччини передали ДСНС пожежні авто';
const received='ДСНС отримала від благодійного фонду «Світло» п’ять генераторів';
const robot='Рятувальники протестували новий робот для гасіння пожеж';

test('ordinary Ukrainian handoff sentences supply only verbatim details',()=>{
  for(const [quote,donor,delivered] of [[direct,'Партнери з Німеччини','пожежні авто'],
    [received,'благодійного фонду «Світло»','п’ять генераторів'],
    ['ДСНС отримала три генератори від партнерів із Канади.','партнерів із Канади','три генератори']]){
    const p=post('Новини дня. '+quote);
    assert.deepEqual(partnerDelivery(p),{quote,donor,recipient:'ДСНС',delivered});
    assert.deepEqual(report([p]).evidence.partners,[p.id]);
    assert.deepEqual(report([p],score('partners')).evidence.partners,[p.id]);
  }
});

test('negation, questions, plans and a topic alone cannot establish delivery',()=>{
  for(const value of ['Благодійний фонд не подарував ДСНС техніку.',
      'Партнери з Німеччини так і не передали ДСНС пожежні авто.',
      'Партнери планують подарувати ДСНС авто.',
      'Благодійний фонд обіцяє, що буде передано ДСНС генератори.',
      'ДСНС отримає генератори від партнерів.',
      'Партнери передали ДСНС пожежні авто?',
      'ДСНС отримала повідомлення від партнерів.', 'Міжнародні партнери ДСНС.']){
    for(const analysis of [null,score('partners')])
      assert.deepEqual(report([post(value)],analysis).evidence.partners,[],value);
  }
  assert.equal(partnerDelivery(post('Партнери відвідали ДСНС. Редакція отримала лист.')),null);
  assert.deepEqual(report([post(direct)],score('partners',false)).evidence.partners,[]);
});

test('innovation uses the cited test sentence, preserving report scope and exclusions',()=>{
  const p=post('Огляд. '+robot+'. Кінець.');
  assert.equal(innovationQuote(p),robot+'.');
  assert.deepEqual(report([p,p]).evidence.innovation,[p.id]);
  assert.deepEqual(report([post('',{title:robot})]).evidence.innovation,[p.id]);
  assert.deepEqual(report([p],score('innovation')).evidence.innovation,[p.id]);
  assert.deepEqual(report([p],score('other',false)).evidence.innovation,[]);
  for(const text of ['Рятувальники протестували роботу системи.',
      'Рятувальники не випробували робота.','Діти протестували нового робота.'])
    assert.deepEqual(report([post(text)]).evidence.innovation,[]);
  assert.deepEqual(report([post('Рятувальники не випробували робота.')],score('innovation')).evidence.innovation,[]);
  assert.deepEqual(report([post(robot,{sample:true})]).evidence.innovation,[]);
  assert.deepEqual(report([post(direct,{published_at:'2026-12-08T10:00:00Z'})]).evidence.partners,[]);
});

test('attribute actual use of a rescue robot in either word order',()=>{
  for(const quote of [
    'До гасіння залучили модульного наземного пожежного робота.',
    'Рятувальники, дві машини та пожежний робот — такі сили залучили до боротьби з пожежею в місті.',
    'ДСНС застосувала пожежного робота для гасіння будівлі.',
    'Для порятунку людей рятувальники використали рятувального робота.',
    'Firefighters deployed a firefighting robot to extinguish a warehouse fire.',
  ]){
    const p=post('Хроніка. '+quote+' Подробиці далі.');
    assert.equal(innovationQuote(p),quote);
    assert.deepEqual(report([p]).evidence.innovation,[p.id]);
    assert.deepEqual(report([p],score('other',false)).evidence.innovation,[]);
  }
});

test('an innovation label cannot turn a planned or denied robot deployment into evidence',()=>{
  for(const text of ['До гасіння залучили три бригади. Пожежного робота не було.',
    'ДСНС планує залучити пожежного робота для гасіння.',
    'Рятувальники не застосували пожежного робота для гасіння.',
    'До гасіння залучили пожежного робота?',
    'До гасіння залучили техніку, але пожежного робота ще чекають.',
    'До гасіння залучили людей і замовили пожежного робота.',
    'Для гасіння використали макет пожежного робота.',
    'ДСНС отримала пожежного робота для майбутніх виїздів.',
    'Firefighters might have used a firefighting robot to extinguish the fire.']){
    assert.equal(innovationQuote(post(text)),undefined);
    for(const analysis of [null,score('innovation')])
      assert.deepEqual(report([post(text)],analysis).evidence.innovation,[],text);
  }
  for(const text of ['ДСНС залучила людей до роботи. Тривають пожежні роботи.',
    'Рятувальники застосували новий метод роботи для гасіння пожежі.'])
    assert.deepEqual(report([post(text)]).evidence.innovation,[]);
});

test('collapse matching accounts of a deployment only in the innovation cards',()=>{
  const quote='До гасіння залучили пожежного робота.';
  const first=post('У Львові загорівся склад. '+quote+' Виклик о 10:05. Ліквідовано о 11:35.',{origin:'dsns'});
  const again=post('Пожежний робот — такі сили залучили до боротьби з пожежею у Львові. Час 10:05 та 11:35.',
    {id:'tg:2',platform:'telegram',published_at:'2026-12-10T08:56:00Z'});
  const other=post(first.text.replace('Львові','Києві'),{id:'rss:3'});
  const later=post(first.text.replace('11:35','12:35'),{id:'rss:4'});
  const result=report([first,again,other,later]);
  assert.equal(result.statistics.posts,4);
  assert.deepEqual(result.evidence.innovation.sort(),[first.id,other.id,later.id]);
});

test('daily cards and donor summary retain labels and cite the source',()=>{
  const field=()=>({childNodes:[{nodeType:3,textContent:''}],children:[],dataset:{}});
  const group=selectors=>({querySelectorAll:key=>selectors[key]||[],querySelector:key=>selectors[key]?.[0]});
  for(const [text,donor,delivered,recipient] of [
    ['Рятувальники Кам’янця отримали генератор від італійських партнерів','італійських партнерів','генератор','Рятувальники Кам’янця'],
    [received,'благодійного фонду «Світло»','п’ять генераторів','ДСНС'],
    ['ДСНС отримала гуманітарну допомогу.\nДонор: Фонд\nПередано: Генератор','Фонд','Генератор','—']]){
    const items=[post(text),post(robot,{id:'rss:2'})],data=report(items);
    const aid=group({'.partner-row-val':[field(),field(),field()],'.partner-donor-name':[field()],'.partner-sources a':[field()]});
    const innovation=group({'.inno-row-content':[field(),field()],'.inno-dsns':[field()],'.inno-title':[field()]});
    const doc={...group({'.partner-card':[aid],'.partner-sum-what':[field()],'.partner-sum-donor':[field()],
      '.inno-card':[innovation],'.inno-summary':[field()],'.sm-platforms':[group({'.sm-platform-card':[{cloneNode:()=>({})}]})]}),
      createTreeWalker:()=>({nextNode:()=>false})};
    fillReport(doc,'daily',{...data,platform_metrics:{}},{items},null);
    const value=(root,key,i=0)=>root.querySelectorAll(key)[i].childNodes[0].textContent;
    assert.equal(value(aid,'.partner-donor-name'),donor);
    assert.equal(value(doc,'.partner-sum-donor'),donor);
    assert.equal(value(doc,'.partner-sum-what'),delivered);
    assert.equal(value(aid,'.partner-row-val'),delivered);
    assert.equal(value(aid,'.partner-row-val',1),recipient);
    assert.equal(aid.querySelector('.partner-sources a').href,items[0].url);
    assert.equal(value(innovation,'.inno-title'),robot);
    assert.ok(value(doc,'.inno-summary').includes(robot));
    assert.equal(value(innovation,'.inno-row-content',1),'—');
    assert.equal(value(innovation,'.inno-dsns'),'—');
  }
});

test('donor punctuation and social prefixes leave quoted evidence intact',()=>{
  for(const name of ['«Світло»','“Світло”','„Світло“','"Світло"']){
    const quote='🚒 Сьогодні ДСНС отримала від благодійного фонду '+name+' п’ять генераторів.';
    assert.deepEqual(partnerDelivery(post(quote)),{quote,donor:'благодійного фонду '+name,
      recipient:'ДСНС',delivered:'п’ять генераторів'});
  }
  const quote='Партнери з Німеччини передали рятувальникам Київщини генератор.';
  assert.deepEqual(partnerDelivery(post(quote)),{quote});
});

test('delivery labels never turn disputed claims into a handoff',()=>{
  for(const prose of ['Партнери не подарували ДСНС генератор.',
    'ДСНС отримає гуманітарну допомогу від партнерів.',
    'Благодійний фонд попросив, щоб рятувальники передали ДСНС гуманітарну допомогу.']){
    const p=post(prose+'\nДонор: Фонд\nПередано: Генератор');
    for(const analysis of [null,score('partners')])assert.deepEqual(report([p],analysis).evidence.partners,[]);
  }
  assert.equal(partnerDelivery(post('ДСНС отримала від партнерів пропозицію допомоги.')),null);
  assert.equal(partnerDelivery(post('Волонтери передали обладнання школі. Рятувальники провели навчання.')),null);
});

test('local recipient and adjectival donor stay verbatim, with the verb delimiting the locality',()=>{
  for(const recipient of ['Рятувальники Львова','Пожежники Київської області','Вогнеборці Івано-Франківська','Рятувальники Камʼянця']){
    const quote=recipient+' отримали три генератори від польських партнерів.';
    assert.deepEqual(partnerDelivery(post(quote)),{quote,donor:'польських партнерів',recipient,delivered:'три генератори'});
  }
  for(const adverb of ['знову','першими','вранці']){
    const quote='Рятувальники '+adverb+' отримали три генератори від польських партнерів.';
    assert.deepEqual(partnerDelivery(post(quote)),{quote});
  }
  assert.equal(partnerDelivery(post('Рятувальники Львова не отримали генератори від польських партнерів.')),null);
});
