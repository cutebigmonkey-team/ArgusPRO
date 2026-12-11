import test from 'node:test';
import assert from 'node:assert/strict';
import {archiveReport} from './archive-report.mjs';
import {speakerDetails} from './daily-document.mjs';

const at=new Date('2031-06-17T12:00:00Z');
const row=(text,id='one',extra={})=>({id,platform:'rss',origin:'general',url:'https://example.org/'+id,
  published_at:'2031-06-17T10:00:00Z',text,...extra});
const make=(items,analysis=null)=>archiveReport({items},analysis,{period:'24h',region:'all',platform:'all'},at);
const speakers=text=>make([row(text)]).daily.speakers;

test('identify regional DSNS statements with local office wording and explicit media attribution',()=>{
  const variants=[
    ['Речник обласного управління ДСНС Тернопільщини','розповів Суспільному про роботу рятувальників.'],
    ['Речник пресслужби ГУ ДСНС України у Житомирській області','у коментарі редакції Житомир.info уточнив місце події.'],
    ['Речник ДСНС Львівщини','на брифінгу повідомив про пошуки.'],
    ['Речник обласного управління Державної служби з надзвичайних ситуацій','зазначив, що пожежу загасили.'],
    ['Речник ДСНС України в місті Києві','в ефірі телемарафону пояснив причини пожежі.']
  ];
  for(const [role,end] of variants){
    const text=role+' Іван Коваль '+end;
    assert.deepEqual(speakers(text),[{name:'Іван Коваль',role,count:1,ids:['one']}],text);
  }
  for(const text of [
    'Про це Суспільному повідомила речниця ГУ ДСНС України у Рівненській області Олена Коваль.',
    'Про це розповіла Суспільному Луцьк речниця обласного управління ДСНС Олена Коваль.',
    'Дані озвучила в телеефірі речниця ДСНС Волині Олена Коваль.',
    'Речниця ДСНС області Олена Коваль каже, що пошуки завершилися.',
    'Про це повідомила Олена Коваль, речниця ГУ ДСНС у Хмельницькій області.',
    'Олена Коваль, речниця ДСНС України, повідомила про перебіг робіт.',
    'Міська голова Луцька Олена Коваль подякувала рятувальникам.',
    'Про це повідомила міська голова Олена Коваль під час зустрічі з рятувальниками.'
  ])assert.deepEqual(speakers(text).map(p=>p.name),['Олена Коваль'],text);
});

test('reject unsupported or detached personal attributions in the daily speaker table',()=>{
  for(const text of [
    'Речник обласного управління ДСНС Тернопільщини Іван Коваль був присутній на брифінгу.',
    'Речниця ДСНС області Олена Коваль не повідомила про подію.',
    'За інформацією пресслужби ГУ ДСНС подію ліквідовано. Олена Коваль, журналістка.',
    'Про це повідомила Суспільному Луцьк колишня речниця ДСНС Олена Коваль.',
    'Про це не повідомила Суспільному Луцьк речниця ДСНС Олена Коваль.',
    'Олена Коваль, колишня речниця ДСНС, повідомила про подію.',
    'Речниця ГУ ДСНС України у Львівській області Олена Коваль. Інша людина повідомила про подію.',
    'Речник ГУ ДСНС Тернопільщини Іван Коваль у коментарі спростував, що дав інтерв’ю.',
    'Про це розповіла Суспільному Кропивницький речниця ДСНС Олена.',
    'Речниця ДСНС Олена Коваль у коментарі Житомир.info не уточнила причини події.',
    'Міська голова Луцька Олена Коваль повідомила про новий маршрут.',
    'Про роботу ДСНС повідомив міський голова Ромнів Іван Коваль.',
    'Речниця ДСНС області Олена Коваль, яку цитувала редакція, не надала коментаря.'
  ])assert.deepEqual(speakers(text),[],text);
});

test('filter daily evidence before limiting source links and count every eligible post once',()=>{
  const text='Речник ДСНС Іван Коваль повідомив про завершення пошуків.';
  const items=Array.from({length:5},(_,i)=>row(text,'blocked'+i,{capture_mode:'search_preview'}));
  items.push(row(text,'blocked5',{source_match:'search_query_only'}),row(text,'rejected'),row(text,'source',{origin:'dsns',title:text}));
  const analysis={assessments:{rejected:{status:'completed',version:'argus-dsns-v1',assessments:{relevance:{value:false}}}}};
  const report=make(items,analysis);
  assert.deepEqual(report.daily.speakers,[{name:'Іван Коваль',role:'Речник ДСНС',count:1,ids:['source']}]);
  assert.equal(report.statistics.posts,8);
  const more=make([...items,...Array.from({length:8},(_,i)=>row(text,'other'+i))],analysis);
  assert.equal(more.daily.speakers[0].count,9);
  assert.equal(more.daily.speakers[0].ids.length,5);
  assert.equal(more.speakers[0].ids.length,5);
  assert.ok(more.daily.speakers[0].ids.every(id=>id.startsWith('other')));
});

test('different regional offices must not be joined just because speaker names match',()=>{
  const a=row('Речниця ГУ ДСНС у Харківській області Олена Коваль повідомила про навчання.','a');
  const b=row('Речниця ГУ ДСНС у Донецькій області Олена Коваль повідомила про навчання.','b');
  const c=row('Речниця Головного управління ДСНС України в Донецькій області Олена Коваль пояснила зміни.','c');
  assert.deepEqual(make([a,b,c]).daily.speakers.map(x=>[x.count,x.ids]),[[2,['b','c']],[1,['a']]]);
});

test('four speakers in one article keep their own statements, even when the teaser names everyone',()=>{
  const lines=['Голова ДСНС Ігор Лис повідомив про навчання',
    'Перша заступниця Голови ДСНС Олена Рибак пояснила зміни',
    'Міністр внутрішніх справ України Антон Бондар повідомив про реформу',
    'Заступниця міністра внутрішніх справ України Ірина Коваль пояснила рішення'];
  const list='У залі були Ігор Лис, Олена Рибак, Антон Бондар та Ірина Коваль.';
  for(const p of [row(lines.join('; ')),row(list,'one',{content:lines.join('. ')+'.',title:'Підсумки наради.'}),
    row(lines.join('\n'),'one',{reportExcerpt:list})]){
    const people=make([p]).daily.speakers;
    assert.equal(people.length,4);
    for(const person of people){
      const detail=speakerDetails(person,[p]);
      assert.equal(detail.comment.replace(/\.$/u,''),lines.find(s=>s.includes(person.name)));
      assert.equal(detail.subject,undefined);
    }
  }
});

test('an earlier speaker or headline cannot replace the attributed text for a namesake',()=>{
  const east='Речниця ГУ ДСНС у Донецькій області Олена Коваль повідомила про навчання.';
  const north='Речниця ГУ ДСНС у Харківській області Олена Коваль пояснила причини негоди.';
  const p=row(east+' '+north);
  const [a,b]=make([p]).daily.speakers;
  const refs=new Map([[p.id,{speaker:[a.name,a.role,'Навчання','Уточнення про навчання.']}]]);
  assert.equal(speakerDetails(a,[p]).comment,east);
  assert.equal(speakerDetails(a,[p],refs).comment,'Уточнення про навчання.');
  assert.equal(speakerDetails(b,[p],refs).comment,north);
});

test('keep a direct quote once, fall back to a separate source for an ambiguous shared clause',()=>{
  const p=row('❗️\n🔵 Рятувальники провели навчання. Голова ДСНС України Іван Коваль: «Усі учасники впоралися».','one');
  const person=make([p]).daily.speakers[0];
  assert.deepEqual(speakerDetails(person,[p]),{post:p,subject:'Рятувальники провели навчання.',comment:'«Усі учасники впоралися»'});
  const ambiguous=row('Голова ДСНС Іван Коваль повідомив про зміни, а речниця ДСНС Олена Лис пояснила деталі.','two');
  const second=row('Очільник ДСНС Іван Коваль повідомив: «Навчання тривають».','three');
  assert.equal(speakerDetails(person,[ambiguous]),undefined);
  const detail=speakerDetails(person,[ambiguous,second]);
  assert.equal(detail.post,second);
  assert.equal(detail.comment,'«Навчання тривають»');
  assert.equal(speakerDetails(person,[{...p,text:'Іван Коваль був на зустрічі.',reportExcerpt:p.text}]),undefined);
  assert.equal(speakerDetails(person,[{...p,capture_mode:'search_preview'}]),undefined);
});

test('a preceding direct quotation does not spill into another speaker’s statement',()=>{
  const first='Голова ДСНС Ігор Лис: «Відбулися навчання.»';
  const next='Речниця ДСНС Олена Рибак пояснила зміни.';
  const p=row(first+' '+next);
  const [a,b]=make([p]).daily.speakers;
  assert.equal(speakerDetails(a,[p]).comment,'«Відбулися навчання.»');
  assert.equal(speakerDetails(b,[p]).comment,next);
  assert.equal(speakerDetails(b,[row('Голова ДСНС Ігор Лис: «Навчання», а '+next)]),undefined);
});

test('platform links use the newest confirmed publisher in-window across feeds',()=>{
  const post=(id,stamp,extra={})=>row('Матеріал',id,{published_at:stamp,...extra});
  const report=make([
    post('yesterday','2031-06-16T08:32:00Z'),
    post('older','2031-06-17T09:00:00Z'),
    post('future','2031-06-17T12:01:00Z'),
    post('preview','2031-06-17T11:59:00Z',{capture_mode:'search_preview'}),
    post('query','2031-06-17T11:55:00Z',{source_match:'search_query_only'}),
    post('new','2031-06-17T11:00:00Z',{origin:'dsns'}),
    post('sample','2031-06-17T11:40:00Z',{sample:true}),
    post('tg',null,{platform:'telegram',publishedAt:'2031-06-17T10:00:00Z'}),
    post('unconfirmed','2031-06-17T10:15:00Z',{platform:'x',source_match:'search_query_only'}),
  ]);
  assert.equal(report.platform_metrics.rss.last_post_id,'new');
  assert.equal(report.platform_metrics.rss.posts,4);
  assert.equal(report.platform_metrics.telegram.last_post_id,'tg');
  assert.equal(report.platform_metrics.x.last_post_id,undefined);
});

test('national DSNS and MVS leadership precede frequent other speakers before applying the card limit',()=>{
  const batch=(text,key,n)=>Array.from({length:n},(_,i)=>row(text,key+i));
  const report=make([
    ...batch('Речник ДСНС Іван Кравчук пояснив зміни.','press',6),
    ...batch('Начальник ГУ ДСНС у Львівській області Петро Гай повідомив про навчання.','region',4),
    ...batch('Міський голова Луцька Павло Бондар повідомив про роботу ДСНС.','mayor',5),
    ...batch('Міністр внутрішніх справ України Антон Бондар повідомив про реформу.','minister',3),
    row('Заступниця міністра внутрішніх справ України Ірина Коваль пояснила рішення.','deputy'),
    row('Перша заступниця Голови ДСНС Олена Рибак пояснила зміни.','dsns'),
    row('Голова ДСНС Ігор Лис повідомив про навчання.','head'),
    row('Очільник ДСНС України Ігор Лис розповів про роботу підрозділів.','head2'),
    row('Колишній голова ДСНС Іван Сад повідомив про навчання.','excluded'),
    row('Голова ДСНС Максим Ліс повідомив про навчання.','preview',{capture_mode:'search_preview'})
  ]);
  assert.deepEqual(report.daily.speakers.map(p=>[p.name,p.count]),[
    ['Ігор Лис',2],['Олена Рибак',1],['Антон Бондар',3],['Ірина Коваль',1],
    ['Іван Кравчук',6],['Павло Бондар',5],['Петро Гай',4]
  ]);
  assert.deepEqual(report.daily.speakers[0].ids,['head','head2']);
});

test('acting heads and deputies require an explicit attribution',()=>{
  for(const role of ['В.о. голови ДСНС','Перший заступник Голови ДСНС',
    'Голова Державної служби України з надзвичайних ситуацій','Глава МВС України',
    'Міністр внутрішніх справ','Державний секретар МВС','Т.в.о. міністра внутрішніх справ']){
    assert.equal(speakers(role+' Іван Коваль заявив про зміни.')[0]?.name,'Іван Коваль',role);
    for(const text of [role+' Іван Коваль відвідав захід.',role+' Іван Коваль не заявив про зміни.',
      'Колишній '+role+' Іван Коваль заявив про зміни.'])
      assert.deepEqual(speakers(text),[],text);
  }
});
