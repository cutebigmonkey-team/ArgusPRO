import test from 'node:test';
import assert from 'node:assert/strict';
import {archiveReport,readReportComments} from './archive-report.mjs';
import {workspaceReportInputs} from './reports.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

const now=new Date('2025-04-15T10:30:00Z');
const stamp='2025-04-15T10:00:00Z',previous='2025-04-15T09:00:00Z',late='2025-04-15T10:31:00Z';
const post=(id,extra={})=>({id,platform:'telegram',origin:'general',text:'Публікація.',
  url:'https://example.org/'+id,published_at:stamp,observed_at:stamp,...extra});
const row=(id,extra={})=>({id,platform:'telegram',post_id:'a',published_at:stamp,...extra});
const descriptor=(sha256,extra={})=>({sha256,first:stamp,last:stamp,platforms:['telegram'],posts:['a'],...extra});
const report=(items,comments)=>archiveReport({items},null,{period:'24h',platform:'all',region:'all'},now,[],comments);
const fetchReplies=async(items,rows,platform='telegram')=>{
  const drive={readCommentsCatalog:async()=>({pages:[descriptor('page',{platforms:[platform]})]}),
    readCommentsPage:async()=>rows};
  const evidence=new Map();
  await readReportComments(drive,items,now,new AbortController().signal,evidence,'24h');
  return evidence;
};

test('verified reply excerpts and Drive pages overlap by external ID, even after a post alias changes',async()=>{
  const comment={id:'101',text:'Допис.',published_at:stamp};
  const items=[post('a',{platform:'instagram',identity_aliases:['old'],likes:5,comments_count:1,
    instagram_comments:[comment,{...comment,id:102,published_at:undefined}],public_comments:[comment,
      {...comment,id:'later',published_at:late},{...comment,id:'older',published_at:previous},
      {...comment,id:'hidden',public:false},{...comment,id:'other',post_id:'wrong'},{...comment,id:'empty',text:''}]})];
  const before=structuredClone(items);
  const replies=await fetchReplies(items,[row('hash1',{post_id:'old',external_id:'101'}),
    row('hash2',{external_id:'101'}),row('hash3',{external_id:'103'}),row('hash4',{external_id:'104',published_at:previous})]
    .map(r=>({...r,platform:'instagram'})),'instagram');
  assert.equal(replies.get('a').size,2);
  const r=report(items,replies);
  assert.deepEqual(r.platform_metrics.instagram.comments,{known:1,total:3,lower_bound:true});
  assert.equal(r.statistics.known_interactions,8);
  assert.equal(r.statistics.engagement,null);
  assert.equal(r.observed_comments.a,3);
  const summary=JSON.parse(createWorkspaceData({items})('/api/analytics/summary?to='+now.toISOString())).body;
  assert.equal(summary.totalComments,2);
  assert.equal(summary.totalInteractions,7);
  assert.equal(summary.metricCoverage.comments.completePosts,0);
  assert.equal(summary.metricCoverage.interactions.completePosts,0);
  assert.deepEqual(items,before);
});

test('one Telegram discussion total is used once, excludes future checks, and never shrinks a newer publisher value',async()=>{
  const items=[post('a',{comments_count:2,likes:3})];
  const evidence=await fetchReplies(items,[
    row('c1',{post_comments_count:140,post_comments_checked_at:'2025-04-15T10:01:00Z'}),
    row('c2',{post_comments_count:125,post_comments_checked_at:'2025-04-15T10:03:00Z'}),
    row('c3',{post_comments_count:125,post_comments_checked_at:'2025-04-15T10:03:00Z'}),
    row('c4',{post_comments_count:9000,post_comments_checked_at:late}),
    row('c5',{post_comments_count:-2,post_comments_checked_at:'2025-04-15T10:07:00Z'}),
    row('c6',{post_comments_count:802.2,collected_at:'2025-04-15T10:08:00Z'}),
  ]);
  const r=report(items,evidence);
  assert.deepEqual(r.platform_metrics.telegram.comments,{known:1,total:125,lower_bound:true});
  assert.equal(r.statistics.known_interactions,128);
  const newer=report([post('a',{comments_count:120,observed_at:'2025-04-15T10:07:00Z'})],evidence);
  assert.deepEqual(newer.platform_metrics.telegram.comments,{known:1,total:120});
});

test('archive reads are bounded, a failed page is disclosed, and completed readings remain available',async()=>{
  const snapshot={items:[post('a')]}, pages=Array.from({length:11},(_,i)=>descriptor(String(i)));
  const seen=[];
  let active=0,peak=0;
  const drive={readArchive:async()=>snapshot,readAnalysis:async()=>null,
    readCommentsCatalog:async()=>({pages:[...pages,pages[0],descriptor('old',{last:previous,first:previous,posts:['other']})]}),
    readCommentsPage:async({sha256})=>{
      seen.push(sha256);active++;peak=Math.max(peak,active);
      await new Promise(resolve=>setImmediate(resolve));
      active--;
      if(sha256==='1')throw Object.assign(new Error('retry'),{status:503});
      return [row(sha256)];
    }};
  const read=workspaceReportInputs(drive,()=>assert.fail('unexpected logout'));
  const result=await read(()=>({snapshot}),true,null,new AbortController().signal,now);
  assert.equal(peak,4);
  assert.equal(seen.length,11);
  assert.equal(result.commentEvidence.get('a').size,10);
  assert.match(result.warning,/архів коментарів/);
  assert.equal(report(snapshot.items,result.commentEvidence).platform_metrics.telegram.comments.total,10);
});

test('access denial is never treated as a partial read',async()=>{
  const snapshot={items:[post('a')]};
  const denied=Object.assign(new Error('denied'),{status:403});
  const drive={readArchive:async()=>snapshot,readAnalysis:async()=>null,
    readCommentsCatalog:async()=>({pages:[descriptor('one')]}),readCommentsPage:async()=>{throw denied;}};
  let loggedOut=0;
  const read=workspaceReportInputs(drive,()=>loggedOut++);
  await assert.rejects(read(()=>({snapshot}),true,null,new AbortController().signal,now),denied);
  assert.equal(loggedOut,1);
});

test('provider aliases preserve known zeroes, totals, separate shares and unknowns in both views',()=>{
  const items=[post('a',{viewsCount:200,likesCount:0,repliesCount:8,repostsCount:7}),
    post('b',{engagement:{views_count:0,reactions_count:50,commentsCount:0,sharesCount:3}}),
    post('c',{stats:{views:'100K',reactionsCount:4,replies_count:4,repostCount:2}}),
    post('d',{comments:0,videoViewCount:10,engagement:{comments:5,likes_count:1}}),post('e',{public_comments:[]})];
  const r=report(items),m=r.platform_metrics.telegram;
  assert.deepEqual(m.comments,{known:4,total:12});
  assert.deepEqual(m.likes,{known:4,total:55});
  assert.deepEqual(m.views,{known:3,total:210});
  assert.deepEqual(m.shares,{known:3,total:12});
  assert.equal(r.statistics.known_interactions,67);
  const summary=JSON.parse(createWorkspaceData({items})('/api/analytics/summary')).body;
  assert.equal(summary.totalComments,12);
  assert.equal(summary.totalInteractions,67);
  assert.deepEqual(summary.metricCoverage.views,{knownPosts:3,totalPosts:5,completePosts:3});
});
