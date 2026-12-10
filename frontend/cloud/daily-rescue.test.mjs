import assert from 'node:assert/strict';
import test from 'node:test';
import {archiveReport,innovationQuote,partnerDelivery} from './archive-report.mjs';

const article=(text,extra={})=>({id:'daily:1',origin:'general',platform:'rss',
  published_at:'2026-10-03T08:00:00Z',url:'https://example.org/rescue',text,...extra});
const day=(post,at='2026-10-03T15:00:00Z')=>archiveReport({items:[post]},null,
  {period:'24h',platform:'all',region:'all'},new Date(at));

test('a named charity, locality and equipment remain attributable and expire with the report period',()=>{
  const donor='Благодійна організація Helping Hands';
  const recipient='рятувальникам Поділля',delivered='один евакуаційний автомобіль';
  const quote=donor+' передала '+recipient+' '+delivered+'.';
  const p=article(quote+' Це п’ята машина за час співпраці.');
  assert.deepEqual(partnerDelivery(p),{donor,recipient,delivered,quote});
  assert.deepEqual(day(p).evidence.partners,[p.id]);
  assert.deepEqual(day(p,'2026-10-04T08:00:01Z').evidence.partners,[]);
  for(const text of ['Це фейк. '+quote,quote.replace('передала','не передала'),
      quote.replace('передала','планує передати'),quote.replace(recipient,'лікарні')]){
    assert.deepEqual(day(article(text)).evidence.partners,[]);
  }
  assert.equal(partnerDelivery(article('Передачу не підтверджено.',{title:quote})),null);
});

test('domestic programme deliveries do not invent an international donor',()=>{
  const recipient='офіцерам-рятувальникам громад Буковини';
  const delivered='три спеціалізовані пікапи';
  const quote='У межах проєкту МВС «Офіцер-рятувальник громади» '+recipient+' передали '+delivered+'.';
  assert.deepEqual(partnerDelivery(article(quote)),{quote,recipient,delivered});
  assert.deepEqual(day(article(quote)).evidence.partners,['daily:1']);
  assert.deepEqual(day(article(quote.replace('передали','передадуть'))).evidence.partners,[]);
});

test('civil inspections and searches quote the completed action only',()=>{
  for(const quote of [
    'Рятувальники під час гасіння складу залучили наземного робота.',
    'Firefighters located two people using a thermal camera.',
    'Firefighters used a thermal imaging camera to find a missing child.',
    'W zlokalizowaniu zaginionej odegrał operator drona z OSP Nowa Wieś.',
  ]){
    const p=article('Огляд. '+quote+' Подробиці далі.');
    assert.equal(innovationQuote(p),quote);
    assert.deepEqual(day(p).evidence.innovation,[p.id]);
    assert.equal(day(p).statistics.assessed,0);
  }
  for(const quote of ['Die Feuerwehr kontrollierte das Haus mit einer Wärmebildkamera.',
    'Eine Drohne mit Wärmebildkamera kam zum Einsatz, um Brandherde aufzuspüren.']){
    assert.equal(innovationQuote(article(quote)),quote);
    assert.deepEqual(day(article(quote)).evidence.innovation,['daily:1']);
  }
  for(const text of ['Фейк. Рятувальники під час гасіння складу залучили наземного робота.',
    'Пожежники придбали наземного робота для тренувань.',
    'Firefighters found a child. A thermal camera was on order.',
    'Firefighters found a missing child with a thermal camera during a drill.',
    'Firefighters used a thermal camera to locate a car.',
    'Die Feuerwehr kontrollierte das Haus mit einer Wärmebildkamera nicht.']){
    assert.equal(innovationQuote(article(text)),undefined,text);
  }
});
