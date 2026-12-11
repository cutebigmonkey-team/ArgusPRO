import test from 'node:test';
import assert from 'node:assert/strict';
import {archiveReport} from './archive-report.mjs';
import {undatedDiscoveryTime} from './analytics-date.mjs';

const now=new Date('2031-06-17T12:00:00Z'),found='2031-06-17T10:00:00Z';
const make=(id,patch={})=>({id,origin:'general',platform:'rss',region:'A',published_at:null,
  discovered_at:found,text:'ДСНС повідомила про пожежу.',...patch});
const report=(items,filters={},analysis=null,sources=[])=>archiveReport({items},analysis,
  {period:'24h',platform:'all',region:'all',dsns:false,...filters},now,sources);

test('require an explicit discovery in the frozen day, never a refresh or a known publication',()=>{
  const items=[
    make('start',{discovered_at:'2031-06-16T15:00:00+03:00'}),
    make('end',{discovered_at:null,discoveredAt:now.toISOString()}),
    make('early',{discovered_at:'2031-06-16T11:59:59Z',observed_at:found}),
    make('late',{discovered_at:'2031-06-17T12:00:01Z'}),
    make('refreshed',{discovered_at:null,observed_at:found,collected_at:found}),
    make('past',{published_at:'2031-06-01T12:00:00Z'}),
    make('future',{publishedAt:'2031-07-01T12:00:00Z'}),
    make('incomplete',{published_at:'2031-06-17'}),
    make('sample',{sample:true}),
  ];
  for(const value of ['2031-06-17T10:00:00','2031-02-29T11:00:00Z',null,123])
    assert.ok(Number.isNaN(undatedDiscoveryTime(make('invalid',{discovered_at:value}))));
  const r=report(items);
  assert.equal(r.statistics.posts,0);
  assert.equal(r.statistics.undated_discoveries.posts,2);
  assert.equal(report(items,{period:'all'}).statistics.undated_discoveries,undefined);
  assert.equal(report(items,{period:'48h'}).statistics.undated_discoveries,undefined);
});

test('isolate discoveries from all published counts, TypeSafe, examples and engagement',()=>{
  const dated=make('dated',{text:'Оголошення про конкурс.',published_at:found});
  const undated=make('undated',{text:'ДСНС ліквідувала пожежу. Врятовано людей.',views:456,comments_count:33});
  const analysis={assessments:{undated:{version:'argus-dsns-v1',status:'completed',
    assessments:{topic:{value:'weather'},sentiment:{value:'negative'},critical:{value:true}}}}};
  const result=report([dated,undated],{},analysis);
  assert.deepEqual(result.statistics.undated_discoveries,{posts:1,platforms:{rss:1},mentions:1,
    media_mentions:1,topics:{fire:1,rescue:1}});
  delete result.statistics.undated_discoveries;
  assert.deepEqual(result,report([dated],{},analysis));
});

test('resolve duplicate identities and corrected publication dates before grouping observations',()=>{
  const older=make('old',{observed_at:found});
  const replacement=make('new',{identity_aliases:['old'],observed_at:now.toISOString()});
  assert.equal(report([older,replacement,older]).statistics.undated_discoveries.posts,1);
  for(const published_at of [found,'2031-05-10T00:00:00Z']){
    const stats=report([older,{...replacement,published_at}]).statistics;
    assert.equal(stats.posts,published_at===found?1:0);
    assert.equal(stats.undated_discoveries,undefined);
  }
});

test('keep both feeds, apply filters, count only credible text and external newsroom mentions',()=>{
  const items=[make('unit',{origin:'dsns',platform:'facebook',text:'ДСНС. ДТП.'}),
    make('other',{platform:'telegram',region:'B'}),
    make('media',{platform:'telegram',source_id:'synthetic',caption:'ДСНС ліквідувала пожежу.'}),
    make('preview',{capture_mode:'search_preview'}),
    make('query',{source_match:'search_query_only'}),
    make('empty',{text:''})];
  const get=filters=>report(items,filters,null,[{id:'synthetic',platform:'telegram',category:'media'}]).statistics.undated_discoveries;
  assert.deepEqual(get({}),{posts:6,platforms:{facebook:1,telegram:2,rss:3},mentions:2,media_mentions:1,
    topics:{fire:2,accidents:1}});
  assert.deepEqual(get({dsns:true}),{posts:1,platforms:{facebook:1},mentions:0,media_mentions:0,topics:{accidents:1}});
  assert.deepEqual(get({platform:'telegram',region:'B'}),{posts:1,platforms:{telegram:1},mentions:1,
    media_mentions:0,topics:{fire:1}});
  assert.equal(get({platform:'vk'}),undefined);
});
