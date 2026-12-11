import test from 'node:test';
import assert from 'node:assert/strict';
import {archiveReport} from './archive-report.mjs';
import {publicationTopics} from './daily-topics.mjs';

const now=new Date('2031-06-17T12:00:00Z'),selection={period:'24h',platform:'all',region:'all',dsns:false};
const post=(id,text,extra={})=>({id,origin:'general',platform:'rss',published_at:'2031-06-17T11:00:00Z',
  url:'https://example.org/'+id,text,...extra});
const report=(items,analysis=null)=>archiveReport({items},analysis,selection,now);
const counts=r=>Object.fromEntries(r.daily_topics.map(t=>[t.topic,t.count]));
const score=(topic,relevance=true)=>({version:'argus-dsns-v1',status:'completed',assessments:{
  topic:{value:topic},relevance:{value:relevance}}});

test('count each distinct publication once per subject across the entire daily window',()=>{
  const fire='Під час пожежі ДСНС врятувала двох людей.';
  const official=post('a',fire,{title:fire,caption:fire,origin:'dsns',platform:'telegram'});
  const r=report([official,official,post('b','Пожар в здании. Спасатели эвакуировали троих жителей.'),
    post('c','ДТП на дорозі.',{content:'Рятувальники деблокували водія з автомобіля.'}),
    post('d','Прогноз економічного розвитку.'),post('e',fire,{capture_mode:'search_preview'}),
    post('f',fire,{source_match:'search_query_only'}),post('empty',''),
    post('old',fire,{published_at:'2031-06-16T11:59:59Z'}),post('future',fire,{published_at:'2031-06-17T12:01:00Z'}),
    post('sample',fire,{sample:true})],{assessments:{a:score('fire'),b:score('rescue',false)}});
  assert.deepEqual(counts(r),{fire:2,rescue:3,accidents:1});
  assert.equal(r.statistics.posts,7);
  assert.deepEqual(r.statistics.topic_coverage,{classified:3,readable:4,overlap:3,verified:2});
  assert.deepEqual(r.topics.map(t=>t.count),[1,1]);
  assert.equal(r.statistics.complaints,null);
  assert.equal(r.statistics.discussion.mentions,0);
});

test('keep every topic beyond five displayed rows and never turn lexical matches into AI ratings',()=>{
  const texts=['Гасіння пожежі.','Завершено пошуково-рятувальні роботи.','Пориви вітру й ожеледиця.',
    'Запрацював клас безпеки.','Гуманітарне розмінування.','ДТП у громаді.',
    'Після обстрілу пошкоджено житлові будинки.','Відключення світла у громаді.'];
  const r=report(texts.map((s,i)=>post('p'+i,s)));
  assert.deepEqual(counts(r),{fire:1,rescue:1,weather:1,prevention:1,mines:1,accidents:1,damage:1,utilities:1});
  assert.equal(r.statistics.topic_coverage.classified,texts.length);
  assert.equal(r.statistics.assessed,0);
  assert.deepEqual(r.topics,[]);
});

test('verified topic and independent second subject both survive without duplicate model labels',()=>{
  const r=report([post('a','Спільна операція під час паводку.'),post('b','Профілактична бесіда у школі.')],
    {assessments:{a:score('rescue'),b:score('other')}});
  assert.deepEqual(counts(r),{weather:1,rescue:1,prevention:1});
  assert.equal(r.daily_topics.find(t=>t.topic==='rescue').verified,true);
  assert.equal(r.statistics.topic_coverage.overlap,1);
});
test('match Ukrainian, Russian and English safety terms without unrelated word stems',()=>{
  for(const [value,topic] of [
    ['Вогнеборці загасили вогонь.','fire'],['Пожарные потушили возгорание.','fire'],
    ['Спасатели спасли двух детей.','rescue'],['Проведено евакуацію мешканців.','rescue'],
    ['Врятовано чотирьох людей.','rescue'],['A family was rescued during a search and rescue operation.','rescue'],
    ['На дорогах сильний туман.','weather'],['Ожидается гололедица.','weather'],
    ['Минная безопасность.','mines'],['Разминирование территории.','mines'],
    ['Правила пожарной безопасности.','prevention'],['Аварийное отключение электричества.','utilities'],
    ['Внаслідок обстрілу є поранені.','damage'],['В ДТП пострадал водитель.','accidents']
  ])assert.ok(publicationTopics([value],false).has(topic),value);
  for(const text of ['Спасибі за вечерю.','Гол врятував матч.','Рецепт врятував вечерю.',
    'Рятувальники взяли участь у спортивних змаганнях.','Поради щодо профілактики грипу.',
    'Мінімальні ціни, пожежник на відпочинку.','https://example.org/ДТП','Ринок повен товарів.',
    'Голкіпер зазнав травми від удару м’ячем.','У бібліотеці відкрито новий клас.'])
    assert.deepEqual([...publicationTopics([text],false)],[],text);
  assert.equal(publicationTopics(['Наслідки атаки.','Пожежа в іншому місті.'],false).has('damage'),false);
});

test('media mentions are a subset of public posts, separate from unit-only or self-references',()=>{
  const r=report([
    post('one','У ГСЧС Украины повідомили про навчання.',{title:'ГУДСНС',caption:'ДСНС'}),
    post('two','Запрошені фахівці ДПРЧ.'),
    post('three','Подяка ДСНСівцям.',{platform:'telegram'}),
    post('four','ДСНС опублікувала звіт.',{origin:'dsns'}),
    post('five','ГУДСНС',{capture_mode:'search_preview'}),
    post('six','Державна служба',{title:'України з надзвичайних ситуацій'}),
    post('seven','Рятувальники приїхали.'),
    post('eight','ДСНС та ДПРЧ.',{origin:'general'})
  ],{assessments:{one:score('other',false)}});
  const s=r.statistics;
  assert.equal(s.discussion.mentions,3);
  assert.equal(s.media_mentions_lower_bound,2);
  assert.deepEqual(s.mention_coverage,{media_examples:['eight'],unit_only:1,media_unit_only:1,media_texts:5});
  assert.equal(s.complaints,null);
});
