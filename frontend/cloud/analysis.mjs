import {projectedRow} from './analytics-view.mjs';
export const topicLabels = {fire:'Пожежі',rescue:'Рятувальні роботи',mines:'Мінна безпека',weather:'Погодні загрози',prevention:'Профілактика',partners:'Допомога партнерів',innovation:'Інновації',other:'Інше'};
import {publicationDay} from './analytics-date.mjs';
export function validateAnalysis(value) {
  if (!value || value.format !== 'argus-typesafe-v1' || !/^[a-f0-9]{64}$/.test(value.snapshot_sha256) ||
      !value.assessments || typeof value.assessments !== 'object' || !Array.isArray(value.reports) || value.reports.length > 5000)
    throw new Error('Невірний формат оцінок TypeSafe.');
  return value;
}
export function assessment(analysis,id) {
  const row = analysis?.assessments?.[id];
  if(row?.status!=='completed' || row.version!=='argus-dsns-v1' ||
    !row.assessments || typeof row.assessments!=='object' || Array.isArray(row.assessments))return null;
  const values=row.assessments, tone=values.sentiment?.value;
  // Reject malformed labels throughout the feed, topics and report evidence.
  if(tone!=null && !['positive','neutral','negative','not_applicable'].includes(tone))
    return {...values,sentiment:{value:null}};
  return values;
}
export function rowChecksum(item,checksum) {
  const canonical=value=>Array.isArray(value)?value.map(canonical):value&&typeof value==='object'?
    Object.fromEntries(Object.keys(value).sort().map(k=>[k,canonical(value[k])])):value;
  return checksum(new TextEncoder().encode(JSON.stringify(canonical(item))));
}
export async function analysisForArchive(result,snapshot,checksum) {
  if(!snapshot.projection && !snapshot.liveSequence && result.snapshot_sha256===snapshot.snapshot_sha256) return result;
  // The worker hashes each complete item as compact, sorted UTF-8 JSON.
  // The verified archive arrives in that key order. An edited item or a
  // representation that cannot reproduce the digest gets no assessment.
  const assessments=Object.create(null);
  let pending=[];
  const flush=async()=>{
    const checked=await Promise.all(pending.map(async([item,row])=>
      (projectedRow(item)?.full??await rowChecksum(item,checksum))===row.content_sha256?[item.id,row]:null));
    for(const match of checked) if(match)assessments[match[0]]=match[1];
    pending=[];
  };
  for(const item of snapshot.items) {
    const row=result.assessments[item.id];
    if(row?.status!=='completed')continue;
    pending.push([item,row]);
    if(pending.length===16)await flush();
  }
  if(pending.length)await flush();
  return {...result,snapshot_sha256:snapshot.snapshot_sha256,reports:[],assessments};
}
export function enrichSummary(body, posts, analysis) {
  const topics = new Map();
  const counters = {assessed:0,unassessed:0,sentimentNotApplicable:0,sentimentUncertain:0,needsReview:0,relevant:0,critical:0,complaints:0,resonance:0,highRisk:0};
  const days = new Map(body.postsByDay.map(d => [d.date,d]));
  for (const d of days.values()) Object.assign(d,{positive:0,neutral:0,negative:0});
  body.sentiment = {positive:0,neutral:0,negative:0};
  const unclassified={topic:'unclassified',label:'Тему не визначено',count:0,positive:0,neutral:0,negative:0};
  body.undatedSentiment={positive:0,neutral:0,negative:0};
  for (const post of posts) {
    const row = analysis?.assessments?.[post.id], a = assessment(analysis,post.id);
    if (!a) {counters.unassessed++;continue;}
    counters.assessed++;
    if (row.needs_review) counters.needsReview++;
    const sentiment = a.sentiment?.value;
    if (Object.hasOwn(body.sentiment,sentiment)) {
      body.sentiment[sentiment]++;
      const day = days.get(post.publicationDay??publicationDay(post.publicationAt));
      if (day) day[sentiment]++;else body.undatedSentiment[sentiment]++;
    } else if (sentiment === 'not_applicable') counters.sentimentNotApplicable++;
    else counters.sentimentUncertain++;
    const topic = a.topic?.value;
    if (Object.hasOwn(topicLabels,topic)) {
      if (!topics.has(topic)) topics.set(topic,{topic,label:topicLabels[topic],count:0,positive:0,neutral:0,negative:0,notApplicable:0});
      const bucket = topics.get(topic);bucket.count++;
      if (Object.hasOwn(body.sentiment,sentiment)) bucket[sentiment]++;
      else if (sentiment === 'not_applicable') bucket.notApplicable++;
    } else if(Object.hasOwn(body.sentiment,sentiment)) {
      unclassified.count++;unclassified[sentiment]++;
    }
    for (const [key,field] of [['relevant','relevance'],['critical','critical'],['complaints','complaint'],['resonance','resonance']])
      if (a[field]?.value === true) counters[key]++;
    if (a.risk?.value === 'high') counters.highRisk++;
  }
  const {positive,neutral,negative}=body.sentiment;
  const sentimentClassified=positive+neutral+negative;
  body.ai = {...counters,sentimentClassified,sentimentUnclassified:posts.length-sentimentClassified,
    updatedAt:analysis?.updated_at || '',available:!!analysis};
  body.topics = [...topics.values()].sort((a,b) => b.count-a.count || a.topic.localeCompare(b.topic));
  body.topicSentiment=body.topics.map(t=>({...t,unknown:t.count-t.positive-t.neutral-t.negative-t.notApplicable}));
  if(unclassified.count)body.topicSentiment.push({...unclassified,unknown:0});
  return body;
}

// A failed refresh may have verified only a subset. Reuse ratings only
// against the very same complete workspace snapshot, never across revisions.
export function recoverArchiveScores(snapshot,workspace,partial){
  const cached=workspace?.analysis;
  if(!cached || workspace.snapshot!==snapshot || snapshot.partial || snapshot.live_degraded ||
    (cached.snapshot_sha256 && cached.snapshot_sha256!==snapshot.snapshot_sha256))return partial;
  if(!partial || partial===cached)return cached;
  const assessments=Object.assign(Object.create(null),partial.assessments);
  for(const [id,row] of Object.entries(cached.assessments || {})){
    if(!assessment(cached,id))continue;
    const next=assessments[id];
    if(!Object.hasOwn(assessments,id) || (assessment(partial,id) &&
        row.content_sha256===next.content_sha256 && Date.parse(row.updated_at)>Date.parse(next.updated_at)))
      assessments[id]=row;
  }
  const latest=Date.parse(cached.updated_at);
  const updated_at=Number.isFinite(latest) && !(Date.parse(partial.updated_at)>=latest)
    ? cached.updated_at : partial.updated_at;
  return {...partial,assessments,updated_at,reports:[]};
}

// Journal refreshes can arrive while receipts are in flight. Carry a verified
// assessment forward only when the complete original row remains identical.
export function unchangedScores(before,after,analysis){
  if(!before||!after||!analysis||before.partial||after.partial)return null;
  if(before===after)return analysis;
  const old=new Map();
  for(const row of before.items)if(Object.hasOwn(analysis.assessments,row.id))old.set(row.id,row);
  const assessments=Object.create(null);
  let updated_at=null;
  for(const row of after.items){
    const prior=old.get(row.id);
    if(!prior||row.sample||!assessment(analysis,row.id))continue;
    if(prior!==row&&JSON.stringify(prior)!==JSON.stringify(row))continue;
    const score=analysis.assessments[row.id];
    assessments[row.id]=score;
    if(!updated_at||Date.parse(score.updated_at)>Date.parse(updated_at))updated_at=score.updated_at;
  }
  if(!Object.keys(assessments).length)return null;
  return {format:'argus-typesafe-v1',snapshot_sha256:after.snapshot_sha256,
    assessments,reports:[],updated_at,incomplete:true};
}
