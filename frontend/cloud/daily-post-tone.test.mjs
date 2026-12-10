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
const one=tone=>({...blank,[tone]:1,unclassified:0,supplemental:1});
const summarize=row=>summarizePostTone([{id:'a'}],new Map([['a',row]]));

test('only retry an abstention and count the post once, even across identical fields',()=>{
  assert.equal(estimatePostTone(negative+' '+context),null);
  assert.equal(estimatePostTone(headline+' '+positive),null);
  assert.deepEqual(summarize({title:negative,text:context}),one('negative'));
  assert.deepEqual(summarize({title:headline,text:positive,content:positive}),one('positive'));
  assert.deepEqual(summarize({text:negative,content:positive}),{...blank,unclassified:0,negative:1});
  assert.deepEqual(summarize({text:context}),blank);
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

test('conflicting supplemental readings abstain, even if the headline is repeated in the text',()=>{
  const title=positive.slice(0,-1);
  for(const row of [
    {title:negative,text:positive},
    {title,text:title+' '+negative},
    {text:positive+' '+negative},
    {text:'Дані уточнюються. '+negative+' '+positive},
    {title:negative,text:context,content:positive},
    {text:'0 '.repeat(700)+negative+'0 '.repeat(800)+positive},
  ])assert.deepEqual(summarize(row),blank);
});

test('ignore previews cut mid-word, link tails, channel prompts, comments and display metadata',()=>{
  assert.deepEqual(summarize({title:'У громаді презентували новий проєкт з енергонезалежності — в…',
    text:'У громаді презентували новий проєкт з енергонезалежності — встановлено сонячні панелі на дахах трьох шкіл.'}),blank);
  assert.deepEqual(summarize({text:'https://example.org/'+'x'.repeat(4096)+'-Дякую-вам-за-допомогу!'}),blank);
  assert.deepEqual(summarize({text:context,content:'Детальніше за посиланням.\nДякуємо за увагу!'}),blank);
  assert.deepEqual(summarize({text:'Дякую!',content:{text:positive},comments:[negative],source_name:positive}),blank);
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
  assert.deepEqual(summarize(row),blank);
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
