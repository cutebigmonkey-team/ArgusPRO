import {assessment, enrichSummary, topicLabels} from './analysis.mjs';
import {publicationDay, publicationTime} from './analytics-date.mjs';
import {toPost} from './workspace-data.mjs';

function startOfKyivDay(now) {
  const midnight=publicationDay(now.toISOString())+'T00:00:00';
  const zone=new Intl.DateTimeFormat('en',{timeZone:'Europe/Kyiv',timeZoneName:'longOffset'});
  const offset=zone.formatToParts(new Date(midnight+'Z')).find(p=>p.type==='timeZoneName').value.slice(3);
  return Date.parse(midnight+offset);
}

const dsnsMention = /(?:ДСНС|Державн[а-яіїєґ]* служб[а-яіїєґ]* України з надзвичайних ситуацій)/iu;

// Count posts once per topic. Literal subjects are a fallback for reporting,
// never a substitute for a model sentiment, risk or relevance assessment.
const literalTopics = [
  ['fire', /пожеж[аіу]|пожежогасін/iu],
  ['rescue', /врятува|порятун|рятувальн.{0,8}робот/iu],
  ['mines', /розмінуван|мінн.{0,6}безпек/iu],
  ['weather', /повін|павод|підтоплен|негод/iu],
  ['prevention', /профілакти|запобіган|правил.{0,8}безпек/iu],
];
// Rescue words also occur in recipes and other figurative uses. Without an
// explicit service context, require an operation or a person/animal being saved.
const rescueOperation=/рятувальн.{0,8}робот|(?:врятува[а-яіїєґ]*|порятун[а-яіїєґ]*)\s+(?:(?:\d+|одну|одного|двох|трьох|кількох)\s+)?(?:людину|людей|дитину|дітей|осіб|постраждалих|потерпілих|чоловіка|жінку|хлопчика|дівчинку|туриста|туристів|тварину|тварин|кота|котів|кошеня|кошенят|собаку|собак|пса|псів)(?=$|[^\p{L}])/iu;

// Attribute statements only where a publication explicitly names the office,
// the person and a reporting verb together. Names in passing are not speakers.
const office='(?<role>голова ДМС України|голова НПУ|командувач НГУ|т\\.в\\.о\\. голови ДПСУ|голова ДСНС|речник ДСНС|речниця ДСНС|міністр внутрішніх справ|державний секретар МВС|заступни(?:к|ця) міністра внутрішніх справ)(?: України)?';
const person=String.raw`(?<name>[А-ЯІЇЄҐ][а-яіїєґ’'-]+\s+[А-ЯІЇЄҐ][а-яіїєґ’'-]+)`;
const attribution=String.raw`(?:повідомив|повідомила|зазначив|зазначила|розповів|розповіла|наголосив|наголосила|пояснив|пояснила)`;
const statements=[
  new RegExp(String.raw`${office}\s+${person}\s+${attribution}(?=[\s,:.!?]|$)`,'iu'),
  new RegExp(String.raw`${attribution}\s+${office}\s+${person}(?=[\s,:.!?]|$)`,'iu'),
];

// Read comment pages only for parents in the two report periods. Keep timestamps
// for distinct comments, never their text, author or other personal fields.
export async function readReportComments(drive, items, now, signal, evidence) {
  const end=now.getTime(), start=end-7*86400000;
  const parents=new Map();
  for(const post of items){
    const at=publicationTime(post.published_at || post.publishedAt);
    if(post.sample || !Number.isFinite(at) || at<start || at>end)continue;
    for(const id of [post.id,...(Array.isArray(post.identity_aliases)?post.identity_aliases:[])]){
      if(typeof id!=='string'||!id)continue;
      const key=post.platform+':'+id;
      parents.set(key,parents.has(key)&&parents.get(key)!==post.id?null:post.id);
    }
  }
  if(!parents.size)return;
  const catalog=await drive.readCommentsCatalog();
  const seenPages=new Set();
  const pages=[...(catalog?.pages || [])].sort((a,b)=>publicationTime(b.last)-publicationTime(a.last));
  for(const page of pages){
    signal.throwIfAborted();
    if(seenPages.has(page.sha256) || publicationTime(page.last)<start || publicationTime(page.first)>end)continue;
    if(!page.platforms.some(platform=>page.posts.some(id=>parents.has(platform+':'+id))))continue;
    let rows;
    try { rows=await drive.readCommentsPage(page); }
    catch(error){if([401,403].includes(error.status))throw error;continue;}
    signal.throwIfAborted();
    seenPages.add(page.sha256);
    for(const row of rows){
      if(!row || row.sample)continue;
      const id=parents.get(row.platform+':'+row.post_id);
      const published=publicationTime(row.published_at);
      // An undated comment observed in this window on an in-window parent
      // already existed by the cutoff; retain that observation as a floor.
      const at=Number.isFinite(published)?published:publicationTime(row.collected_at);
      if(!id || typeof row.id!=='string' || !row.id || !Number.isFinite(at) || at<start || at>end)continue;
      if(!evidence.has(id))evidence.set(id,new Map());
      evidence.get(id).set(row.id,at);
    }
  }
}

export function archiveReport(snapshot,analysis,selection,now=new Date(),sources=[],commentEvidence=null) {
  const {period,platform,region,dsns}=selection, end=now.getTime();
  const hours={'24h':24,'48h':48,'7d':168,'30d':720};
  const start=period==='all'?null:period==='today'?startOfKyivDay(now):end-hours[period]*3600000;
  // The same archive identity can be visible in both feed views. Count the
  // latest non-sample row once, without modifying the verified source record.
  const posts=[...new Map(snapshot.items.filter(p=>!p.sample).map(p=>[p.id,p])).values()].filter(p=>{
    if(p.sample || (platform!=='all' && platform!==p.platform) || (region!=='all' && region!==p.region) || (dsns && p.origin!=='dsns')) return false;
    const t=publicationTime(p.published_at || p.publishedAt);
    return Number.isFinite(t) ? t<=end && (start===null || t>=start) : start===null;
  }).map(toPost);
  const orderTime=p=>{const t=publicationTime(p.publishedAt);return Number.isFinite(t)?t:-Infinity;};
  posts.sort((a,b)=>orderTime(b)-orderTime(a)||a.id.localeCompare(b.id));
  const summary=enrichSummary({postsByDay:[]},posts,analysis);
  const {positive,neutral,negative}=summary.sentiment, classified=positive+neutral+negative;
  const percent=n=>classified?Math.round(1000*n/classified)/10:null;
  const evidence={top:[],positive:[],negative:[],critical:[],complaints:[],resonance:[],innovation:[],partners:[],civilEmergencies:[],officialCorrections:[]};
  const narratives={positive:new Map(),negative:new Map()};
  const informationRisks=[],reputationRisks=[];
  const flagCoverage={critical:0,complaint:0,resonance:0,criticism:0};
  let sentimentNotApplicable=0;
  let mediaMentions=0, mediaArticles=0, reachLowerBound=null;
  const reportTopics=new Map();
  const addTopic=(topic,p,verified)=>{
    const group=reportTopics.get(topic) || {topic,count:0,post_id:p.id,verified:false};
    if(verified && !group.verified){group.post_id=p.id;group.verified=true;}
    group.count++;
    reportTopics.set(topic,group);
  };
  const mediaSources=new Set(sources.filter(source=>
    source.references?.some(ref=>ref.kind==='verified_public_profile' && ref.owner_kind==='media')
    || /^(?:media|змі|медіа)$/iu.test(source.category || '')
  ).map(source=>source.platform+':'+source.id));
  const speakers=new Map();
  const videoSentiment={positive:0,neutral:0,negative:0};
  const videoChannels=new Map();
  const correspondence=[],negativeVideos=[];
  let knownInteractions=0, measuredPosts=0, negativeMedia=0, mediaWithTone=0;
  let rebuttals=0, declarations=0;
  const topicPosts=new Map(), platforms=new Map(), platformMetrics=Object.create(null);
  const observedComments=Object.create(null);
  for(const p of posts) {
    const archived=commentEvidence?.get(p.id);
    let observed=0;
    if(archived)for(const at of archived.values())if(at<=end && (start===null || at>=start))observed++;
    const commentFloor=observed>p.commentsCount;
    const comments=Math.max(p.commentsCount,observed);
    if(commentFloor)observedComments[p.id]=observed;
    platforms.set(p.platform,(platforms.get(p.platform)||0)+1);
    const row=platformMetrics[p.platform] ||= {posts:0,likes:{known:0,total:0},comments:{known:0,total:0},
      shares:{known:0,total:0},views:{known:0,total:0}};
    row.posts++;
    if(p.likesKnown || p.commentsKnown || commentFloor){
      knownInteractions+=p.likes+comments;
      measuredPosts++;
    }
    if(p.platform==='youtube' && p.sourceName && p.sourceName!==p.platform)
      videoChannels.set(p.sourceName,(videoChannels.get(p.sourceName)||0)+1);
    for(const [key,value,known] of [['likes',p.likes,p.likesKnown],['comments',comments,p.commentsKnown||commentFloor],
      ['shares',p.shares,p.sharesKnown],['views',p.views,p.viewsKnown]]) {
      if(known){row[key].known++;row[key].total+=value;}
    }
    if(commentFloor)row.comments.lower_bound=true;
    if(p.reachKnown)reachLowerBound=Math.max(reachLowerBound??0,p.reach);
    const a=assessment(analysis,p.id);
    const body=[p.title,p.text].filter(Boolean).join(' ');
    const mentions=dsnsMention.test(body);
    const media=['rss','website','web','news'].includes(p.platform) || mediaSources.has(p.platform+':'+p.sourceId);
    if(media){
      mediaArticles++;
      if(mentions)mediaMentions++;
    }
    const match=statements[0].exec(body) || statements[1].exec(body);
    if(match && /^[А-ЯІЇЄҐ][а-яіїєґ’'-]+ [А-ЯІЇЄҐ][а-яіїєґ’'-]+$/u.test(match.groups.name) && (mentions || p.origin==='dsns' || /МВС|внутрішніх справ|НПУ|НГУ|ДПСУ|ДМС/iu.test(match.groups.role))){
      const {role,name}=match.groups, key=(role+' '+name).toLocaleLowerCase('uk');
      const speaker=speakers.get(key) || {role,name,count:0,ids:[],reach_lower_bound:null};
      if(p.reachKnown)speaker.reach_lower_bound=Math.max(speaker.reach_lower_bound??0,p.reach);
      speaker.count++;
      if(speaker.ids.length<5)speaker.ids.push(p.id);
      speakers.set(key,speaker);
    }
    const subject=a?.topic?.value;
    const relevant=a?.relevance?.value !== false &&
      (p.origin==='dsns' || mentions || a?.relevance?.value===true);
    // Use attributed civil-protection notices and official corrections only.
    const emergencyService=/МЧС (?:России|РФ)|МЧС Москв/iu.test(p.sourceName);
    if(emergencyService && /павод|затоплен|подтоплен|наводнен|пожар|эвакуаци/iu.test(body)
      && evidence.civilEmergencies.length<5)evidence.civilEmergencies.push(p.id);
    if(relevant){
      if(p.origin==='dsns' && /(?:спростовуємо|спростувала|спростували) (?:цю |поширену )?(?:неправдиву інформацію|фейк)|ця інформація не відповідає дійсності/iu.test(body)){
        rebuttals++;
        if(/пропаганд|ворож.{1,12}медіа|російськ.{1,12}(?:медіа|канал)/iu.test(body) && evidence.officialCorrections.length<3)evidence.officialCorrections.push(p.id);
      }
      if(/(?:електронн.{1,4}|щорічн.{1,4}) деклараці|деклараці.{1,4} (?:про доходи|посадов)/iu.test(body))declarations++;
      if(correspondence.length<3 && /(?:інформаційн(?:ий|ого|і) запит|звернення громадян|письмове звернення|запит на публічну інформацію)/iu.test(body))
        correspondence.push(p.id);
    }
    // International coverage often names a local rescue service rather than DSNS.
    const civilProtection=relevant || /рятувальник|вогнебор|пожежник|пожежн.{0,10}служб|цивільн.{0,8}захист|firefighters?|fire (?:and rescue )?service/iu.test(body);
    if(Object.hasOwn(topicLabels,subject))addTopic(subject,p,true);
    else {
      const match=literalTopics.find(([topic,pattern])=>pattern.test(body) &&
        (topic!=='rescue' || civilProtection || rescueOperation.test(body)));
      if(match)addTopic(match[0],p,false);
    }
    if(civilProtection && a?.relevance?.value!==false){
      const transfer=/(?:передали|передав|передала|передано|отримали|отримала|отримано|подарува|donated|handed over)/iu.test(body);
      const aid=/(?:гуманітарн|допомог.{0,20}партнер|від партнерів|благодійн|міжнародн.{0,12}партнер|(?:донор|партнер)\s*:|humanitarian|donated)/iu.test(body);
      if(evidence.partners.length<5 && subject!=='partners' && transfer && aid && !/не\s+(?:отрима|переда)/iu.test(body))evidence.partners.push(p.id);
      const innovation=/інноваці|нов[а-яіїєґ]+ технологі|випробува.{0,70}(?:робот|датчик|сенсор)|tested.{0,65}(?:rescue robot|firefighting robot)/iu.test(body);
      if(evidence.innovation.length<5 && subject!=='innovation' && innovation)evidence.innovation.push(p.id);
    }
    if(!a) continue;
    for(const field of ['critical','complaint','resonance']){
      if(typeof a[field]?.value==='boolean')flagCoverage[field]++;
    }
    if (p.platform==='youtube' && Object.hasOwn(videoSentiment,a.sentiment?.value)) videoSentiment[a.sentiment.value]++;
    const tone=a.sentiment?.value, topic=a.topic?.value;
    // TypeSafe sentiment is explicitly about DSNS. An urgent threat is a
    // separate flag; it must never become criticism in the weekly report.
    if(['positive','neutral','negative','not_applicable'].includes(tone))flagCoverage.criticism++;
    if(tone==='not_applicable')sentimentNotApplicable++;
    if(media && ['positive','neutral','negative'].includes(tone)){
      mediaWithTone++;
      if(tone==='negative')negativeMedia++;
    }
    if(tone==='negative' && p.platform==='youtube' && negativeVideos.length<3)negativeVideos.push(p.id);
    if(Object.hasOwn(topicLabels,topic) && Object.hasOwn(narratives,tone)){
      const bucket=narratives[tone], item=bucket.get(topic) || {topic,count:0,post_id:p.id};
      item.count++;bucket.set(topic,item);
    }
    if(['high','medium'].includes(a.risk?.value) && informationRisks.length<5)informationRisks.push(p.id);
    // General information risks and urgent events do not establish a risk to
    // DSNS's reputation. Keep only applicable complaints or assessed criticism.
    const dsnsTone=['positive','neutral','negative'].includes(tone);
    if(dsnsTone && (a.complaint?.value===true || tone==='negative' && ['high','medium'].includes(a.risk?.value)) &&
      reputationRisks.length<5)reputationRisks.push(p.id);
    if(Object.hasOwn(topicLabels,topic) && !topicPosts.has(topic)) topicPosts.set(topic,p.id);
    const matches={top:a.relevance?.value,critical:a.critical?.value,complaints:a.complaint?.value,resonance:a.resonance?.value,
      positive:a.sentiment?.value==='positive',negative:a.sentiment?.value==='negative',innovation:subject==='innovation',partners:subject==='partners'};
    for(const [key,match] of Object.entries(matches)) if(match===true && evidence[key].length<5) evidence[key].push(p.id);
  }
  return {
    ...(snapshot.partial || snapshot.live_degraded ? {coverage:'partial'} : {}),
    filters:{period,platform,region,dsns,start:start===null?null:start/1000,end:end/1000},
    statistics:{posts:posts.length,media_mentions_lower_bound:mediaMentions,media_articles:mediaArticles,reach_lower_bound:reachLowerBound,video_sentiment:videoSentiment,
      video_channels:[...videoChannels.entries()].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0])).slice(0,5).map(([name])=>name),
      official_rebuttals:rebuttals,declaration_mentions:declarations,
      negative_media:mediaWithTone?negativeMedia:null,known_interactions:measuredPosts?knownInteractions:null,assessed:summary.ai.assessed,
      critical:flagCoverage.critical?summary.ai.critical:null,complaints:flagCoverage.complaint?summary.ai.complaints:null,
      criticism:flagCoverage.criticism?negative:null,
      resonance:flagCoverage.resonance?summary.ai.resonance:null,flag_coverage:flagCoverage,
      positive,neutral,negative,sentiment_classified:classified,negative_percent:percent(negative),positive_neutral_percent:percent(positive+neutral),
      sentiment_not_applicable:sentimentNotApplicable,sentiment_unknown:summary.ai.assessed-classified-sentimentNotApplicable,
      engagement:!Object.keys(observedComments).length && posts.length && posts.every(p=>p.engagementKnown)?posts.reduce((n,p)=>n+p.likes+p.commentsCount,0):null},
    narratives:Object.fromEntries(Object.entries(narratives).map(([tone,topics])=>[tone,
      [...topics.values()].sort((a,b)=>b.count-a.count || a.topic.localeCompare(b.topic))])),
    evidence:{...evidence,informationRisks,reputationRisks,correspondence,negativeVideos},topics:summary.topics.slice(0,5).map(t=>({topic:t.topic,count:t.count,post_id:topicPosts.get(t.topic)})),
    speakers:[...speakers.values()].sort((a,b)=>b.count-a.count||a.name.localeCompare(b.name,'uk')),
    daily_topics:[...reportTopics.values()].sort((a,b)=>b.count-a.count || a.topic.localeCompare(b.topic)).slice(0,5),
    recent:posts.filter(p=>p.title || p.text).slice(0,10).map(p=>p.id),platforms:[...platforms].map(([platform,posts])=>({platform,posts})),
    observed_comments:observedComments, platform_metrics:platformMetrics, generated_at:now.toISOString(),status:'draft',note:'Показники розраховано за публікаціями архіву. Оцінки TypeSafe враховано лише для перевірених версій публікацій.'
  };
}
