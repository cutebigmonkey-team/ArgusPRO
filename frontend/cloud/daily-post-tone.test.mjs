import test from 'node:test';
import assert from 'node:assert/strict';
import {estimatePostTone,summarizePostTone} from './post-tone.mjs';
import {archiveReport} from './archive-report.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

const positive='Дякую вам за допомогу!';
const negative='Відомо про загибель двох людей.';
const context='Жителям міста вже відомі обставини події.';
const headline='Київська обласна державна адміністрація';
const blank={positive:0,neutral:0,negative:0,unclassified:1};
const estimate=tone=>({...blank,[tone]:1,unclassified:0,estimated:1});
const one=tone=>({...blank,[tone]:1,unclassified:0,supplemental:1});
const summarize=row=>summarizePostTone([{id:'a'}],new Map([['a',row]]));

test('only retry an abstention and count the post once, even across identical fields',()=>{
  assert.equal(estimatePostTone(negative+' '+context),null);
  assert.equal(estimatePostTone(headline+' '+positive),null);
  assert.deepEqual(summarize({title:negative,text:context}),one('negative'));
  assert.deepEqual(summarize({title:headline,text:positive,content:positive}),one('positive'));
  assert.deepEqual(summarize({text:negative,content:positive}),{...blank,unclassified:0,negative:1});
  assert.deepEqual(summarize({text:context}),estimate('neutral'));
});

test('independent sentences, hidden content and long windows can supply a confident estimate',()=>{
  assert.deepEqual(summarize({text:'У Дніпрі сталася пожежа. '+context}),one('neutral'));
  assert.deepEqual(summarize({text:context+' '+negative}),one('negative'));
  assert.deepEqual(summarize({title:context+' '+negative}),one('negative'));
  assert.deepEqual(summarize({text:context,content:positive}),one('positive'));
  const padding='0000 '.repeat(240);
  for(const text of [padding+negative+padding,padding.repeat(4)+negative]){
    assert.equal(estimatePostTone(text),null);
    assert.deepEqual(summarize({text}),one('negative'));
  }
});

test('conflicting fragments produce only a preliminary whole-post class',()=>{
  const title=positive.slice(0,-1);
  for(const row of [
    {title:negative,text:positive},
    {title,text:title+' '+negative},
    {text:positive+' '+negative},
    {text:'Дані уточнюються. '+negative+' '+positive},
    {title:negative,text:context,content:positive},
    {text:'0 '.repeat(700)+negative+'0 '.repeat(800)+positive},
  ]){
    const totals=summarize(row);
    assert.equal(totals.estimated,1);
    assert.equal(totals.supplemental,undefined);
    assert.equal(totals.positive+totals.neutral+totals.negative,1);
  }
});

test('ignore previews cut mid-word, link tails, channel prompts, comments and display metadata',()=>{
  assert.deepEqual(summarize({title:'У громаді презентували новий проєкт з енергонезалежності — в…',
    text:'У громаді презентували новий проєкт з енергонезалежності — встановлено сонячні панелі на дахах трьох шкіл.'}),estimate('neutral'));
  assert.deepEqual(summarize({text:'https://example.org/'+'x'.repeat(4096)+'-Дякую-вам-за-допомогу!'}),blank);
  assert.deepEqual(summarize({text:context,content:'Детальніше за посиланням.\nДякуємо за увагу!'}),estimate('neutral'));
  assert.deepEqual(summarize({text:'Дякую!',content:{text:positive},comments:[negative],source_name:positive}),estimate('positive'));
  assert.deepEqual(summarizePostTone([{id:'absent',text:negative}],new Map()),blank);
});

test('changing the secondary field invalidates the cached result without mutating a row',()=>{
  const row={text:context,content:positive};
  const copy=structuredClone(row);
  assert.deepEqual(summarize(row),one('positive'));
  assert.deepEqual(summarize(row),one('positive'));
  assert.deepEqual(row,copy);
  row.content=negative;
  assert.deepEqual(summarize(row),one('negative'));
  delete row.content;
  assert.deepEqual(summarize(row),estimate('neutral'));
});

test('analytics and both reports share supplemental counts without inventing TypeSafe judgments',()=>{
  const a={id:'a',platform:'rss',origin:'general',published_at:'2026-10-30T10:00:00Z',text:context,content:negative};
  const snapshot={items:[a,{...a,id:'b',identity_aliases:['a']},{...a,id:'c',sample:true}]};
  const summary=JSON.parse(createWorkspaceData(snapshot)('/api/analytics/summary')).body;
  assert.equal(summary.totalPosts,1);
  assert.deepEqual(summary.postTone,one('negative'));
  assert.deepEqual(summary.sentiment,{positive:0,neutral:0,negative:0});
  for(const period of ['24h','7d']){
    const {statistics,evidence}=archiveReport(snapshot,null,{period,platform:'all',region:'all'},new Date('2026-10-30T12:00:00Z'));
    assert.deepEqual(statistics.post_tone,one('negative'));
    assert.equal(statistics.assessed,0);
    assert.equal(statistics.criticism,null);
    assert.deepEqual(evidence.negative,[]);
  }
});

test('short titles, captions and low-confidence text count once, apart from TypeSafe',()=>{
  const inputs=[
    {text:'Пожежа'}, {title:'Дякую!'}, {text:'Дані'}, {caption:'Great!'}, {text:'не добре'},
    {description:'Пожежники'}, {text:'😢'}, {text:'Супер'}, {transcript:'Спасибо!'},
    {text:'https://example.org/',caption:'https://example.org/news',description:'Awful!'},
    {text:'1 '.repeat(750)+'Thanks'}, {text:'Дані',full_text:'Дані'},
  ];
  for(const [index,label] of ['negative','positive','neutral','positive','negative','neutral','negative',
      'positive','positive','negative','positive','neutral'].entries())
    assert.deepEqual(summarize(inputs[index]),estimate(label),String(index));
  const items=inputs.map((row,i)=>({id:'s'+i,platform:'rss',origin:i%2?'general':'dsns',
    published_at:'2026-12-10T12:30:00Z',...row}));
  const {statistics:s}=archiveReport({items},null,{period:'24h',platform:'all',region:'all'},new Date('2026-12-10T18:00:00Z'));
  assert.equal(s.posts,12);
  assert.equal(s.post_tone.estimated,12);
  assert.equal(s.post_tone.unclassified,0);
  assert.equal(s.assessed,0);
  assert.equal(s.negative_percent,null);
  const summary=JSON.parse(createWorkspaceData({items})('/api/analytics/summary')).body;
  assert.deepEqual(summary.postTone,s.post_tone);
  assert.deepEqual(summary.postToneByDay,[{date:'2026-12-10',positive:5,neutral:3,negative:4,unclassified:0}]);
  assert.equal(summary.ai.assessed,0);
});

test('media-only rows and links cannot acquire a tone from metadata or unrelated text',()=>{
  const raw={text:'',url:'https://example.org/',source_name:positive,comments:[negative],files:[{type:'photo'}]};
  assert.deepEqual(summarize(raw),blank);
  raw.caption='Дякую';
  assert.deepEqual(summarize(raw),estimate('positive'));
  raw.caption='https://example.org/thanks';
  assert.deepEqual(summarize(raw),blank);
  raw.text='Відомо про';
  raw.full_text=negative;
  assert.deepEqual(summarize(raw),{...blank,negative:1,unclassified:0});
  raw.full_text=positive;
  assert.equal(summarize(raw).estimated,1);
});

test('short incident updates respect negation and containment without reversing a death into praise',()=>{
  for(const text of ['Загиблих немає.', 'Ніхто не постраждав!', 'Пожежу ліквідовано.', 'Не було загиблих.', 'Загиблих не було.',
    'Постраждалих немає, пожежу ліквідовано.', 'Пожежу локалізовано. Без жертв.',
    'Постраждалих не виявлено','Загиблих і травмованих немає','Не загинув','Без поранених',
    'Нет погибших','Пострадавших нет. Пожар ликвидирован.'])
    assert.deepEqual(summarize({text}),estimate('neutral'),text);
  assert.deepEqual(summarize({text:'Є постраждалі'}),estimate('negative'));
  assert.equal(summarize({text:'Пожежу ліквідовано. Відомо про загибель двох людей.'}).negative,1);
});
