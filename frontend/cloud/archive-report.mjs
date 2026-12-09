import {assessment, enrichSummary, topicLabels} from './analysis.mjs';
import {publicationDay, publicationTime} from './analytics-date.mjs';
import {toPost} from './workspace-data.mjs';

function startOfKyivDay(now) {
  const midnight=publicationDay(now.toISOString())+'T00:00:00';
  const zone=new Intl.DateTimeFormat('en',{timeZone:'Europe/Kyiv',timeZoneName:'longOffset'});
  const offset=zone.formatToParts(new Date(midnight+'Z')).find(p=>p.type==='timeZoneName').value.slice(3);
  return Date.parse(midnight+offset);
}

export function archiveReport(snapshot,analysis,selection,now=new Date()) {
  const {period,platform,region,dsns}=selection, end=now.getTime();
  const hours={'24h':24,'48h':48,'7d':168,'30d':720};
  const start=period==='all'?null:period==='today'?startOfKyivDay(now):end-hours[period]*3600000;
  const posts=[...new Map(snapshot.items.filter(p=>!p.sample).map(p=>[p.id,p])).values()].filter(p=>{
    if(p.sample || (platform!=='all' && platform!==p.platform) || (region!=='all' && region!==p.region) || (dsns && p.origin!=='dsns')) return false;
    const t=publicationTime(p.published_at);
    return Number.isFinite(t) ? t<=end && (start===null || t>=start) : start===null;
  }).map(toPost);
  const orderTime=p=>{const t=publicationTime(p.publishedAt);return Number.isFinite(t)?t:-Infinity;};
  posts.sort((a,b)=>orderTime(b)-orderTime(a)||a.id.localeCompare(b.id));
  const summary=enrichSummary({postsByDay:[]},posts,analysis);
  const {positive,neutral,negative}=summary.sentiment, classified=positive+neutral+negative;
  const percent=n=>classified?Math.round(1000*n/classified)/10:null;
  const evidence={top:[],positive:[],negative:[],critical:[],complaints:[],resonance:[],innovation:[],partners:[]};
  const topicPosts=new Map(), platforms=new Map(), platformMetrics=Object.create(null);
  const candidates={innovation:[],partners:[],dsns:[],youtubePositive:[],youtubeNegative:[]};
  const origins={dsns:0,general:0,unknown:0};
  // These are literal mentions of a role, not identification of an individual
  // or evidence that they spoke. Never assign one deputy to several slots.
  const rolePatterns={
    minister:/(?:^|[^\p{L}])міністр(?:а|у|ом|ові)?\s+(?:внутрішніх справ|МВС)(?=$|[^\p{L}])/iu,
    secretary:/(?:державн\p{L}*\s+секретар\p{L}*\s+МВС)/iu,
    police:/(?:голов\p{L}*\s+(?:НПУ|Національн\p{L}*\s+поліці\p{L}*))/iu,
    guard:/(?:командувач\p{L}*\s+(?:НГУ|Національн\p{L}*\s+гварді\p{L}*))/iu,
    migration:/(?:голов\p{L}*\s+(?:ДМС|Державн\p{L}*\s+міграційн\p{L}*\s+служб\p{L}*))/iu,
    border:/(?:голов\p{L}*\s+(?:ДПСУ|Державн\p{L}*\s+прикордонн\p{L}*\s+служб\p{L}*))/iu,
    rescue:/(?:голов\p{L}*\s+ДСНС)/iu,
    spokesperson:/(?:речник\p{L}*\s+ДСНС)/iu,
  };
  const roles=Object.fromEntries(Object.keys(rolePatterns).map(key=>[key,{count:0,ids:[]}]));
  const byTopic=new Map(), relevantPosts=[], riskDetails=Object.create(null);
  const dsnsMention=/(?:^|[^\p{L}])(?:ДСНС|Державн\p{L}* служб\p{L}* (?:України )?з надзвичайн\p{L}* ситуац\p{L}*)(?=$|[^\p{L}])/iu;
  const rescueContext=/(?:ДСНС|рятуваль|пожеж|цивільн\p{L}* захист|firefight|rescue|civil protection)/iu;
  const innovationContext=/(?:інновац|роботиз|робот\p{L}*|технолог|екзоскелет|innovation|robotic|technology)/iu;
  const partnerContext=/(?:передал[аио]|передан[оіа]|отримал[аио]|отримано|гуманітарн\p{L}* допомог|міжнародн\p{L}* допомог|donated|delivered|humanitarian aid)/iu;
  let mediaMentions=0, engagementKnown=0, engagementComplete=0, engagementTotal=0;
  const push=(list,id)=>{if(list.length<5)list.push(id);};
  for(const p of posts) {
    platforms.set(p.platform,(platforms.get(p.platform)||0)+1);
    const row=platformMetrics[p.platform] ||= {posts:0,likes:{known:0,total:0},comments:{known:0,total:0},
      shares:{known:0,total:0},views:{known:0,total:0}};
    row.posts++;
    for(const [key,value,known] of [['likes',p.likes,p.likesKnown],['comments',p.commentsCount,p.commentsKnown],
      ['shares',p.shares,p.sharesKnown],['views',p.views,p.viewsKnown]]) {
      if(known){row[key].known++;row[key].total+=value;}
    }
    origins[p.origin]++;
    if(p.likesKnown||p.commentsKnown){engagementKnown++;engagementTotal+=p.likes+p.commentsCount;}
    if(p.engagementKnown)engagementComplete++;
    const a=assessment(analysis,p.id);
    const body=[p.title,p.text].join(' ');
    const relevant=p.origin==='dsns'||a?.relevance?.value===true||dsnsMention.test(body);
    if(relevant){push(candidates.dsns,p.id);relevantPosts.push(p);}
    for(const [key,pattern] of Object.entries(rolePatterns)){
      // A deputy or former official is not the current officeholder.
      if(/(?:заступник|екс[- ]|колишн\p{L}*)\s*(?:міністр|голов|командувач|речник|державн)/iu.test(body))continue;
      if(pattern.test(body)){roles[key].count++;push(roles[key].ids,p.id);}
    }
    if(['rss','web','website'].includes(p.platform) && dsnsMention.test(body))mediaMentions++;
    // Local report evidence only: never submit these matches to TypeSafe or
    // treat a lexical hit as a verified category/sentiment.
    if(rescueContext.test(body) && innovationContext.test(body))push(candidates.innovation,p.id);
    if(rescueContext.test(body) && partnerContext.test(body))push(candidates.partners,p.id);
    if(!a) continue;
    if(p.platform==='youtube' && a.sentiment?.value==='positive')push(candidates.youtubePositive,p.id);
    if(p.platform==='youtube' && a.sentiment?.value==='negative')push(candidates.youtubeNegative,p.id);
    const topic=a.topic?.value;
    if(Object.hasOwn(topicLabels,topic)){
      const bucket=byTopic.get(topic)||{topic,positive:0,negative:0,criticalNegative:0};
      if(a.sentiment?.value==='positive')bucket.positive++;
      if(a.sentiment?.value==='negative'){
        bucket.negative++;
        if(a.critical?.value===true||a.complaint?.value===true)bucket.criticalNegative++;
      }
      byTopic.set(topic,bucket);
    }
    if(Object.hasOwn(topicLabels,topic) && !topicPosts.has(topic)) topicPosts.set(topic,p.id);
    const matches={top:a.relevance?.value,critical:a.critical?.value,complaints:a.complaint?.value,resonance:a.resonance?.value,
      positive:a.sentiment?.value==='positive',negative:a.sentiment?.value==='negative',innovation:topic==='innovation',partners:topic==='partners'};
    for(const [key,match] of Object.entries(matches)) if(match===true && evidence[key].length<5) evidence[key].push(p.id);
    if(evidence.critical.includes(p.id)||evidence.complaints.includes(p.id)){
      riskDetails[p.id]={risk:['low','medium','high'].includes(a.risk?.value)?a.risk.value:null,
        likes:p.likesKnown?p.likes:null,comments:p.commentsKnown?p.commentsCount:null};
    }
  }
  return {
    filters:{period,platform,region,dsns,start:start===null?null:start/1000,end:end/1000},
    statistics:{posts:posts.length,assessed:summary.ai.assessed,critical:summary.ai.critical,complaints:summary.ai.complaints,resonance:summary.ai.resonance,
      positive,neutral,negative,sentiment_classified:classified,negative_percent:percent(negative),positive_neutral_percent:percent(positive+neutral),
      engagement:engagementKnown?engagementTotal:null,engagement_known:engagementKnown,engagement_complete:engagementComplete,
      media_mentions:mediaMentions,origins},
    evidence,candidates,roles,risk_details:riskDetails,topic_sentiment:[...byTopic.values()],
    relevant_recent:relevantPosts.slice(0,5).map(p=>p.id),topics:summary.topics.slice(0,5).map(t=>({topic:t.topic,count:t.count,post_id:topicPosts.get(t.topic)})),
    recent:posts.slice(0,5).map(p=>p.id),platforms:[...platforms].map(([platform,posts])=>({platform,posts})),
    platform_metrics:platformMetrics, generated_at:now.toISOString(),status:'draft',note:'Показники розраховано за публікаціями архіву. Оцінки TypeSafe враховано лише для перевірених версій публікацій.'
  };
}
