import assert from 'node:assert/strict';
import test from 'node:test';
import {archiveReport,readReportComments,noticeQuote,innovationQuote} from './archive-report.mjs';

const stamp='2031-06-17T10:00:00Z',now=new Date('2031-06-17T12:00:00Z');
const selection={period:'24h',platform:'all',region:'all'};
const post=(id,content,extra={})=>({id,content,origin:'general',platform:'rss',
  published_at:stamp,text:'Короткий вступ до публікації.',url:'https://example.org/'+id,...extra});
const report=(items,sources=[],analysis=null)=>archiveReport({items},analysis,selection,now,sources);

test('a full article supplements a teaser across both feeds without inventing assessments or double counting',()=>{
  const address='Речниця ДСНС Олена Коваль повідомила про пожежу в будинку.';
  const tech='Фахівці ДСНС ознайомилися з фінським обладнанням для захисних споруд.';
  const rows=[
    post('brief',address,{title:address}),
    post('aid','Партнери з Канади передали ДСНС два автомобілі.'),
    post('unit',tech,{origin:'dsns',platform:'telegram'}),
    post('thanks','Міський голова подякував рятувальникам ДСНС за допомогу.'),
    post('class','Рятувальники відкрили клас безпеки для дітей.'),
    post('weather','ДСНС видала штормове попередження про ожеледицю.'),
  ];
  const snapshot=structuredClone(rows);
  const r=report(rows);
  assert.deepEqual(r.statistics.origins,{general:5,dsns:1,unknown:0});
  assert.equal(r.statistics.media_mentions_lower_bound,4);
  assert.deepEqual(r.evidence.partners,['aid']);
  assert.deepEqual(r.evidence.publicThanks,['thanks']);
  assert.deepEqual(r.evidence.innovation,['unit']);
  assert.equal(innovationQuote(rows[2]),tech);
  assert.equal(r.daily.speakers[0].name,'Олена Коваль');
  assert.equal(r.daily.speakers[0].count,1);
  assert.ok(r.daily.events.some(e=>e.id==='brief'));
  assert.deepEqual(Object.fromEntries(r.daily_topics.map(t=>[t.topic,t.count])),
    {fire:1,prevention:1,weather:1,partners:1,innovation:1});
  assert.equal(r.statistics.assessed,0);
  assert.equal(r.statistics.negative_percent,null);
  assert.deepEqual(rows,snapshot);
});

test('topic totals include verified material beyond display limits',()=>{
  const rows=Array.from({length:9},(_,i)=>post('aid'+i,'Рятувальники отримали генератор від партнерів.'));
  const r=report(rows);
  assert.deepEqual(r.evidence.partners,['aid0']);
  assert.equal(r.daily_topics[0].topic,'partners');
  assert.equal(r.daily_topics[0].count,rows.length);
  assert.equal(r.daily_topics[0].verified,false);
  assert.equal(r.statistics.assessed,0);
});

test('search previews cannot displace real evidence or turn article fragments into claims',()=>{
  const item='Партнери з Канади передали ДСНС генератор.';
  const inputs=Array.from({length:6},(_,i)=>post('bad'+i,item,{capture_mode:'search_preview'}));
  inputs.push(post('query',item,{source_match:'search_query_only'}),post('real',item),
    post('split','повідомила про роботу рятувальників.',{text:'Речниця ДСНС Олена Коваль'}),
    post('denied','Це фейк.',{text:item}));
  const r=report(inputs);
  assert.deepEqual(r.evidence.partners,['real']);
  assert.deepEqual(r.daily.speakers,[]);
  assert.equal(r.statistics.media_articles,3);
  assert.equal(r.statistics.posts,inputs.length);
});

test('reports preserve attributed civilian and information notices without inflating DSNS corrections',()=>{
  const source={id:'press',platform:'telegram',url:'https://t.me/CenterCounteringDisinformation'};
  const human='Омбудсмен України Іван Коваль повідомив про переговори щодо евакуації цивільних.';
  const agency='ЦПД виявив мережу псевдомедіа, що поширює дезінформацію.';
  const account={platform:'telegram',source_id:'press',source_url:source.url};
  const row=post('human',human),network=post('network',agency,account);
  const r=report([row,network,post('region','Триває евакуація мешканців громади.',{origin:'dsns',platform:'telegram'}),
    post('alias',agency,{...account,source_url:source.url+'2'}),
    post('mimic',agency,{...account,source_id:'wrong'}),
    post('preview',agency,{...account,capture_mode:'search_preview'}),
    post('split','Обговорили евакуацію людей.',{text:'Омбудсмен Іван Коваль повідомив про іншу тему.'}),
    post('old',human,{published_at:'2031-06-15T00:00:00Z'})],[source]);
  assert.deepEqual(r.evidence.civilNotices,['human','region']);
  assert.deepEqual(r.evidence.informationNotices,['network']);
  assert.deepEqual(r.daily.speakers.map(s=>s.ids),[['human']]);
  assert.equal(r.statistics.official_rebuttals,0);
  assert.equal(noticeQuote(row,'civilNotices'),human);
  assert.equal(noticeQuote(network,'informationNotices'),agency);
  const excluded={status:'completed',version:'argus-dsns-v1',assessments:{relevance:{value:false}}};
  const hidden=report([row,network],[source],{assessments:{human:excluded,network:excluded}});
  assert.deepEqual(hidden.evidence.informationNotices,[]);
  assert.deepEqual(hidden.evidence.civilNotices,[]);
  assert.deepEqual(hidden.daily.speakers,[]);
});

test('a daily reader skips older pages and aliases but still merges distinct present-day comments',async()=>{
  const older='2031-06-16T09:00:00Z';
  const items=[post('old','',{published_at:older}),post('new','',{identity_aliases:['alias'],comments:0})];
  const page=(id,at)=>({platforms:['rss'],posts:[id],sha256:id,first:at,last:at});
  const pages=[page('old',stamp),page('alias',stamp),page('new',older)];
  const reads=[],evidence=new Map();
  await readReportComments({
    readCommentsCatalog:async()=>({pages}),
    readCommentsPage:async page=>{
      reads.push(page.sha256);
      return [{id:'ok',post_id:'alias',platform:'rss',published_at:stamp},
        {id:'ok',post_id:'new',platform:'rss',published_at:stamp},
        {id:'old',post_id:'new',platform:'rss',published_at:older}];
    }
  },items,now,new AbortController().signal,evidence,'24h');
  assert.deepEqual(reads,['alias']);
  assert.equal(evidence.get('new').size,1);
  const r=archiveReport({items},null,selection,now,[],evidence);
  assert.equal(r.platform_metrics.rss.comments.total,1);
  assert.equal(r.platform_metrics.rss.comments.lower_bound,true);
});

test('discussion counts direct mentions and observed engagement without inferring complaints',()=>{
  const title='ДСНС нагадує про правила безпеки.';
  const at=Date.parse(stamp);
  const items=[
    post('a',title,{public_metrics:{like_count:4,reply_count:1,impression_count:52}}),
    post('b',title,{platform:'tiktok',statsV2:{digg_count:'6',playCount:'100',commentCount:'3'}}),
    post('c',title,{origin:'dsns',likes:120}),
    post('d',title,{capture_mode:'search_preview',likes:240}),
    post('e','Публікація без згадки.',{likes:60}),
    post('f',title,{likes:110,source_match:'search_query_only'}),
    post('g',title,{likes:100,published_at:'2031-06-15T00:00:00Z'}),
    post('h',title,{stats:{like_count:5},engagement:{likes:0},statsV2:{commentCount:'9K',playCount:'9876543210123456'}}),
  ];
  const comments=new Map([['a',new Map([['one',at],['two',at],['three',at]])]]);
  const r=archiveReport({items},null,selection,now,[],comments);
  assert.deepEqual(r.statistics.discussion,{mentions:3,comments:6,comment_posts:2,reactions:10,reaction_posts:3});
  assert.equal(r.evidence.discussion,'b');
  assert.equal(r.statistics.assessed,0);
  assert.equal(r.statistics.complaints,null);
  assert.equal(r.statistics.resonance,null);
  assert.deepEqual(r.evidence.reputationRisks,[]);
  assert.deepEqual(r.platform_metrics.tiktok.views,{known:1,total:100});
  assert.deepEqual(r.platform_metrics.rss.views,{known:1,total:52});
  assert.deepEqual(r.platform_metrics.rss.comments,{known:1,total:3,lower_bound:true});
});

test('one repeated rescue excerpt gets one slot and cannot crowd out later evidence',()=>{
  const first='Вогнеборці використали гідравлічні ножиці для деблокування людини.';
  const second='Рятувальники обстежили будинок за допомогою тепловізора.';
  const noCase='ДСНС відзначили за інноваційні підходи до проведення заходів.';
  const items=[post('abstract',noCase),...Array.from({length:7},(_,i)=>
    post('duplicate'+i,'Репортаж '+i+'. '+(i?'🚒 ':'')+first,{origin:i%2?'general':'dsns'})),
    post('later',second),post('plan','Рятувальники планують придбати гідравлічні ножиці для деблокування людини.')];
  const r=report(items);
  assert.equal(r.statistics.posts,10);
  assert.deepEqual(r.evidence.innovation,['duplicate0','later']);
  assert.equal(innovationQuote(items[0]),undefined);
  assert.equal(innovationQuote(items[1]),first);
  const tag={status:'completed',version:'argus-dsns-v1',assessments:{topic:{value:'innovation'}}};
  const labelled=report([items[0]],[],{assessments:{abstract:tag}});
  assert.deepEqual(labelled.evidence.innovation,[]);
  assert.equal(labelled.daily_topics[0].topic,'innovation');
});

test('repeat coverage counts but leaves room for a separate handover',()=>{
  const repeated='Партнери з Канади передали ДСНС два автомобілі.';
  const items=Array.from({length:8},(_,i)=>post('copy'+i,repeated));
  items.push(post('next','Партнери з Канади передали ДСНС три генератори.'));
  const r=report(items);
  assert.deepEqual(r.evidence.partners,['copy0','next']);
  assert.equal(r.daily_topics.find(t=>t.topic==='partners').count,9);
});

test('retracted complaints and sarcastic thanks are not evidence of public feedback',()=>{
  const complaint='Мешканці подали скаргу на дії ДСНС.';
  for(const content of [complaint+' Повідомлення спростували.',complaint+' Ця інформація не відповідає дійсності.',
      'Пишуть, що мешканці подали скаргу на дії ДСНС, але це неправда.',
      'Дякую ДСНС за чергову бездіяльність!', 'Дякую ДСНС за запізнення!']){
    const r=report([post('excluded',content)]);
    assert.deepEqual(r.evidence.publicComplaints,[],content);
    assert.deepEqual(r.evidence.publicThanks,[],content);
    assert.deepEqual(r.evidence.reputationRisks,[]);
  }
  assert.deepEqual(report([post('valid',complaint)]).evidence.publicComplaints,['valid']);
});

test('evidence after the feed preview and in captions stays attributable to its own publication',()=>{
  const statement='Голова ДСНС Іван Лис повідомив про навчання.';
  const preview='Огляд дня. ',handover='Партнери з Канади передали ДСНС два автомобілі.';
  const items=[post('extended','',{text:preview,text_may_be_truncated:true,full_text:preview+statement}),
    post('wrong','',{full_text:statement}),post('media','',{text:'',caption:handover}),
    post('different','',{text:'Партнери з Канади передали',caption:'ДСНС два автомобілі.'}),
    post('preview','',{capture_mode:'search_preview',transcript:statement})];
  const r=report(items);
  assert.deepEqual(r.daily.speakers.map(entry=>entry.ids),[['extended']]);
  assert.deepEqual(r.evidence.partners,['media']);
  assert.equal(r.statistics.posts,5);
});
