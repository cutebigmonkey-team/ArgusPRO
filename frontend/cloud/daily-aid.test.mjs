import assert from 'node:assert/strict';
import test from 'node:test';
import {archiveReport,partnerDelivery} from './archive-report.mjs';
import {deliveryDetails} from './daily-document.mjs';

const post=(text,extra={})=>({id:'aid',platform:'rss',origin:'general',text,
  published_at:'2031-03-12T09:00:00Z',url:'https://example.org/aid',...extra});
const day=(row,relevance)=>archiveReport({items:[row]},relevance===undefined?null:{
  assessments:{aid:{status:'completed',version:'argus-dsns-v1',
    assessments:{topic:{value:'partners'},relevance:{value:relevance}}}}
},{period:'24h',platform:'all',region:'all'},new Date('2031-03-12T17:00:00Z'));

test('regional receipts keep the cited supplies and crew without inventing a donor or a score',()=>{
  for(const [quote,recipient,delivered] of [
    ['Вогнеборці Полтавщини отримали нову пожежну автоцистерну.','Вогнеборці Полтавщини','нову пожежну автоцистерну'],
    ['У Луцьку рятувальникам передали 15 комплектів захисного одягу.','рятувальникам','15 комплектів захисного одягу'],
    ['Підрозділам ДСНС було передано дві мотопомпи.','Підрозділам ДСНС','дві мотопомпи'],
    ['Передано рятувальникам Київської області захисні каски.','рятувальникам Київської області','захисні каски'],
    ['Для пожежників передали дихальні апарати.','пожежників','дихальні апарати'],
    ['Новий автомобіль передали вогнеборцям.','вогнеборцям','Новий автомобіль'],
    ['Пожежно-рятувальній частині передали засоби індивідуального захисту.','Пожежно-рятувальній частині','засоби індивідуального захисту']
  ]){
    const row=post('Події регіону.',{content:quote});
    assert.deepEqual(partnerDelivery(row),{quote,recipient,delivered},quote);
    const r=day(row);
    assert.deepEqual(r.evidence.partners,[row.id],quote);
    assert.equal(r.statistics.assessed,0);
    assert.equal(deliveryDetails(row,false).donor,undefined);
  }
});

test('a complete headline supports attribution only within the current verified selection',()=>{
  const title='Львівські рятувальники отримали три генератори від польських партнерів';
  const row=post('',{title,origin:'dsns',platform:'telegram'});
  assert.deepEqual(partnerDelivery(row),{quote:title,recipient:'Львівські рятувальники',
    delivered:'три генератори',donor:'польських партнерів'});
  assert.deepEqual(day(row).evidence.partners,['aid']);
  assert.deepEqual(day(row,false).evidence.partners,[]);
  for(const fields of [{sample:true},{capture_mode:'search_preview'},{source_match:'search_query_only'},
    {published_at:'2031-03-11T16:59:59Z'},{text:'Передачу запланували на наступний місяць.'},
    {text:'Факт передачі не підтвердили.'},{content:'Генератори закупили за власні кошти.'}])
    assert.deepEqual(day({...row,...fields}).evidence.partners,[],JSON.stringify(fields));

  const quote='Міська рада передала рятувальникам два вогнегасники.';
  assert.deepEqual(partnerDelivery(post(quote)),{quote,donor:'Міська рада',recipient:'рятувальникам',delivered:'два вогнегасники'});
  const labelled=post('ДСНС отримала гуманітарну допомогу.\nДонор: Тестовий фонд',{platform:'tiktok'});
  assert.deepEqual(day(labelled).evidence.partners,['aid']);
  assert.equal(deliveryDetails(labelled,false).donor,'Тестовий фонд');
});

test('plans, payments and supplies meant for others stay out even with an aid topic',()=>{
  for(const text of [
    'Рятувальники не отримали обладнання.',
    'Вогнеборцям планують передати пожежний автомобіль.',
    'Пожежникам передали обладнання?',
    'Рятувальники отримали лист від партнерів.',
    'Підрозділ ДСНС закупив пожежні рукави.',
    'Рятувальники отримали автомобіль за власні кошти.',
    'ДСНС передала гуманітарну допомогу жителям.',
    'Рятувальники отримали генератори для лікарні.',
    'Волонтери передали громаді обладнання. Рятувальники провели заняття.',
    'ДСНС. Партнери передали генератор. Одержувач невідомий.',
    'Донор: Тестовий фонд\nПередано: Генератор\nОдержувач: Школа'
  ]){
    const row=post(text,{origin:'dsns'});
    assert.equal(partnerDelivery(row,true),null,text);
    assert.deepEqual(day(row,true).evidence.partners,[],text);
  }
});
