import test from 'node:test';
import assert from 'node:assert/strict';
import {selectDailyEvents} from './daily-events.mjs';

const row=(id,text,props={})=>({id,text,origin:'general',source_name:'Місцеві новини',published_at:'2026-01-01T10:00:00Z',...props});
const fire='У Луцьку рятувальники загасили пожежу в будинку.';
const cases=[
  row('fire',fire+' Люди не постраждали.'),
  row('school','Офіцери ДСНС відкрили клас безпеки для учнів.'),
  row('aid','Рятувальники отримали авто для евакуації від партнерів.'),
  row('rescue','У Рівному рятувальники врятували жінку на озері.'),
  row('search','У Черкасах завершені пошуки людей. Рятувальники розібрали завали.'),
];

test('select one item per subject before several fires and keep source text',()=>{
  const latest=row('second','У Харкові вогнеборці загасили пожежу у лікарні.');
  const input=[latest,...cases];
  const copy=structuredClone(input);
  const selected=selectDailyEvents(input);
  assert.deepEqual(input,copy);
  assert.deepEqual(selected.map(p=>p.id).sort(),cases.map(p=>p.id).sort());
  assert.deepEqual(selected.find(p=>p.id==='fire'),{id:'fire',title:fire.slice(0,-1),summary:'Люди не постраждали.'});
  assert.deepEqual(selectDailyEvents([latest]).map(p=>p.id),['second']);
  assert.deepEqual(selectDailyEvents([]),[]);
});

test('drop repeated reports, keep separate places and prefer the more recent version',()=>{
  const update=row('update','🔥 Рятувальники у Луцьку загасили пожежу в будинку. Постраждалих немає.',
    {publishedAt:'2026-01-01T11:00:00Z',published_at:undefined});
  const copy=row('copy',fire+' Інші подробиці.',{published_at:'2026-01-01T09:00:00Z'});
  const other=row('other',fire.replace('Луцьку','Львові'));
  assert.deepEqual(selectDailyEvents([copy,cases[0],update,other]).map(p=>p.id),['update','other']);
});

test('exclude off-topic reports, attributed foreign services, samples, previews and denied claims',()=>{
  const invalid=[
    row('oil','Ціни на пальне та повідомлення про ДСНС. Пожежа в порту.'),
    row('news','Головні події тижня. '+fire),
    row('foreign',fire,{source_name:'ТАСС'}),
    row('sample',fire,{sample:true}),
    row('snippet',fire,{capture_mode:'search_preview'}),
    row('search',fire,{source_match:'search_query_only'}),
    row('rumor','ДСНС спростувала фейк. '+fire),
    row('empty','',{origin:'dsns'}),
    row('figure','Новий рецепт врятував вечерю.'),
  ];
  assert.deepEqual(selectDailyEvents(invalid),[]);
});

test('accept verified full content even when there is no text attribute',()=>{
  const [event]=selectDailyEvents([row('weather',null,{origin:'dsns',content:'⚠️ Попередження про небезпечні погодні явища. Завтра на заході очікують град. Підпишіться на наш канал.'})]);
  assert.equal(event.summary,'Завтра на заході очікують град.');
  assert.equal(event.title,'Попередження про небезпечні погодні явища');
});

test('do not label a rescue by a firefighter as a fire or drop a qualification',()=>{
  const [event]=selectDailyEvents([row('one','Пожежники врятували собаку, який не міг самостійно вибратися з ями.')]);
  assert.equal(event.title,'Рятувальні роботи');
  assert.match(event.summary,/не міг/u);
  assert.deepEqual(selectDailyEvents([row('two','У Москві рятувальники загасили пожежу в будинку.')]),[]);
});
