import assert from 'node:assert/strict';
import test from 'node:test';
import {archiveReport,partnerDelivery,innovationQuote} from './archive-report.mjs';
import {deliveryDetails,technologyDetails} from './daily-document.mjs';

const at=new Date('2031-07-16T12:00:00Z');
const row=(text,extra={})=>({text,id:'unit',origin:'general',platform:'rss',
  url:'https://example.org/notice',published_at:'2031-07-16T11:20:00Z',...extra});
const report=(item,analysis=null)=>archiveReport({items:[item]},analysis,
  {period:'24h',platform:'all',region:'all'},at);

test('a completed handover preserves word order, equipment, regional office and known provider',()=>{
  for(const [quote,recipient,delivered,donor] of [
    ['На Львівщині надзвичайникам передали новий пожежно-рятувальний автомобіль.',
      'надзвичайникам','новий пожежно-рятувальний автомобіль'],
    ['Головне управління ДСНС України у Львівській області отримало нову техніку.',
      'Головне управління ДСНС України у Львівській області','нову техніку'],
    ['До ГУ ДСНС у Рівненській області надійшли чотири мотопомпи.',
      'ГУ ДСНС у Рівненській області','чотири мотопомпи'],
    ['Два генератори надійшли до рятувальників області.','рятувальників області','Два генератори'],
    ['Міська рада передала нові автомобілі рятувальникам.','рятувальникам','нові автомобілі','Міська рада'],
    ['Уряд Канади передав рятувальникам 20 генераторів.','рятувальникам','20 генераторів','Уряд Канади'],
    ['Рятувальники одержали три комплекти гідравлічного інструменту від обласної ради.',
      'Рятувальники','три комплекти гідравлічного інструменту','обласної ради'],
    ['Підрозділи ДСНС отримали три пожежно-рятувальні автомобілі від уряду Японії.',
      'Підрозділи ДСНС','три пожежно-рятувальні автомобілі','уряду Японії'],
    ['Міська рада передала мотопомпу для потреб рятувальників.','рятувальників','мотопомпу','Міська рада'],
    ['Сьогодні, 16 липня, рятувальникам Київщини вручили ключі від п’яти нових автомобілів.',
      'рятувальникам Київщини','ключі від п’яти нових автомобілів'],
  ]){
    const p=row('Повідомлення громади.',{content:quote});
    assert.deepEqual(partnerDelivery(p),{quote,recipient,delivered,...(donor?{donor}:{})},quote);
    assert.equal(deliveryDetails(p,false).context,'«'+quote+'»');
    const r=report(p);
    assert.deepEqual(r.evidence.partners,[p.id],quote);
    assert.equal(r.statistics.assessed,0);
  }
});

test('purpose, timing, commercial and disputed claims prevent a handover card even with a topic',()=>{
  const score={assessments:{unit:{status:'completed',version:'argus-dsns-v1',assessments:{topic:{value:'partners'}}}}};
  for(const text of [
    'Підрозділам ДСНС планують вручити ключі від двох автомобілів.',
    'Рятувальники отримали генератори для місцевих мешканців.',
    'Рятувальники отримали обладнання. Його передадуть жителям громади.',
    'Підрозділи ДСНС не одержали допомоги.',
    'Міська рада передала генератори для потреб лікарні. Рятувальники чергували на місці.',
    'Підрозділам ДСНС передали обладнання? Уточнюємо.',
    'На правах реклами. Надзвичайники отримали новий автомобіль.',
    'Рятувальники отримали обладнання. Це не так.',
    'Рятувальники одержали генератор. Інформацію спростували.',
    'Рятувальники отримали обладнання за власні кошти.',
  ]){
    assert.equal(partnerDelivery(row(text),true),null,text);
    assert.deepEqual(report(row(text),score).evidence.partners,[],text);
  }
});

test('a civil tool and its action must be bound to the same crew, clause and publication',()=>{
  for(const literal of [
    'Рятувальники за допомогою гідравлічного інструменту деблокували водія.',
    'За допомогою гідравлічного аварійно-рятувального інструменту надзвичайники деблокували двох людей.',
    'Бійці ДСНС, використовуючи автодрабину, врятували двох людей.',
    'Вогнеборці відкачали 250 кубометрів води за допомогою мотопомп.',
    'Рятувальники з понівеченого авто за допомогою гідравлічних ножиць деблокували чоловіка.',
    'За допомогою тепловізора рятувальники відшукали зниклу жінку.',
  ]){
    const p=row('Огляд.',{caption:literal,platform:'telegram'});
    assert.equal(innovationQuote(p),literal,literal);
    assert.equal(technologyDetails(p).summary,'«'+literal+'»');
    assert.deepEqual(report(p).evidence.innovation,[p.id]);
    assert.deepEqual(report({...p,capture_mode:'search_preview'}).evidence.innovation,[]);
    assert.deepEqual(report({...p,published_at:'2031-07-15T11:00:00Z'}).evidence.innovation,[]);
  }
  for(const text of [
    'Рятувальники замовили нову автодрабину для порятунку людей.',
    'Пожежники перевірили мотопомпу. Діти за допомогою мотопомпи відкачали воду.',
    'Рятувальники за допомогою гідравлічного інструменту не деблокували водія.',
    'Під час тренувань надзвичайники за допомогою автодрабини врятували людину.',
    'Рятувальники за допомогою мотопомпи відкачали воду. Купуйте обладнання у нас.',
    'Рятувальники за допомогою мотопомпи відкачали воду. Дані не підтвердили.',
    'На прохання водія рятувальники за допомогою гідравлічного інструменту деблокували ворота.',
  ])assert.equal(innovationQuote(row(text)),undefined,text);
});

test('official alert capabilities can be in the same list as a named weather app, never in separate fields',()=>{
  const name='Офіційний застосунок УкрГМЦ «цеПогода».';
  const intro=' У застосунку можна:\n';
  const feature='отримувати офіційні попередження про небезпечні та стихійні метеорологічні явища';
  const list=intro+'• переглядати прогноз;\n• '+feature+'.';
  for(const p of [row(name+list),row('Прогноз.',{content:name+list}),
    row(name+intro+'• переглядати прогноз;\n'.repeat(20)+'• '+feature+'.')]){
    const quote=innovationQuote(p);
    assert.ok(quote?.includes(feature));
    assert.ok((p.content||p.text).includes(quote));
    assert.deepEqual(report(p).evidence.innovation,[p.id]);
    assert.equal(report(p).statistics.assessed,0);
  }
  for(const p of [row(name),row(name+' Хмарно. Підписуйтесь на наші сторінки.'),
    row(list,{title:name}),row(name,{content:list}),row(name+' В іншому застосунку можна: '+feature),
    row(name+intro+'не '+feature),row('Неофіційний застосунок УкрГМЦ «цеПогода».'+list),
    row(name+list,{capture_mode:'search_preview'})]){
    assert.equal(innovationQuote(p),undefined,p.text);
    assert.deepEqual(report(p).evidence.innovation,[]);
  }
});

test('equipment use and partner projects are reported separately without inventing material deliveries',()=>{
  const partner='ДСНС створила спецпроєкт із безпеки. Ініціативу «Безпечні громади» розробили фахівці ДСНС за підтримки ЮНІСЕФ.';
  const field='До робіт залучили 32 рятувальники і 8 одиниць техніки ДСНС.';
  const one=row(partner,{id:'project'}),two=row(field,{id:'scene',origin:'dsns'});
  const r=archiveReport({items:[one,two,{...one,id:'again',source_name:'B'},{...two,id:'unit2'}]},null,
    {period:'24h',region:'all',platform:'all'},at);
  assert.equal(r.daily.projects.length,1);
  assert.match(r.daily.projects[0].quote,/ЮНІСЕФ/);
  assert.equal(r.daily.teams.length,1);
  assert.equal(r.daily.teams[0].quote,field);
  assert.equal(r.statistics.posts,4);
  assert.deepEqual(r.evidence.partners,[]);
  assert.deepEqual(r.evidence.innovation,[]);
  for(const text of [partner.replace('розробили','не розробили').replace('створила','планує'),field.replace('залучили','не залучили'),
    'Партнери передали ДСНС 8 одиниць техніки.', 'Під час навчання залучили 5 одиниць техніки ДСНС.',
    'Фахівці ДСНС створили проєкт. Патріотичний концерт відбувся за підтримки Фонду.',
    'Фахівці ДСНС планують створити проєкт за підтримки Фонду.',
    'Збір коштів. '+partner, 'Це фейк. '+field]){
    const d=report(row(text)).daily;
    assert.deepEqual(d.projects,[],text);
    assert.deepEqual(d.teams,[],text);
  }
  for(const extra of [{published_at:'2031-07-15T09:10:00Z'},{published_at:null},
    {capture_mode:'search_preview'},{url:'javascript:void(0)'},{sample:true}]){
    const d=report(row(partner+' '+field,extra)).daily;
    assert.deepEqual(d.projects,[]);
    assert.deepEqual(d.teams,[]);
  }
});

test('a complete paragraph on an official alert feature survives long lists and source footers',()=>{
  const p=row('Про небезпечну погоду. Для цього є офіційний застосунок «цеПогода» від Українського гідрометеорологічного центру ДСНС України. 📲 У застосунку можна: ▪ обрати місто; ▪ отримувати офіційні попередження про небезпечні та стихійні метеорологічні явища від фахівців. Що це дає? Детальніше на сайті.');
  assert.equal(report(p).evidence.innovation.length,1);
  assert.match(technologyDetails(p).task,/цеПогода/);
});

test('quoted project names survive punctuation and are attributed once across outlets',()=>{
  const project='Кейс «Місто безпеки», створений ДСНС спільно з агенцією North. Studio за підтримки ЮНІСЕФ, — здобув нагороду.';
  const day=report(row('Відзначено спільну роботу. '+project));
  assert.equal(day.daily.projects.length,1);
  assert.ok(project.includes(day.daily.projects[0].quote));
  assert.deepEqual(day.evidence.partners,[]);
});
