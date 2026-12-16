// Translate the verified private snapshot into the existing Argus UI contract.
// No fixtures, remote images, or invented engagement/sentiment data.
import {assessment,enrichSummary} from './analysis.mjs';
import {projectedRow} from './analytics-view.mjs';
import {analyticsPostTone} from './post-tone.mjs';
import {createDsnsUnitIndex} from './dsns-units.mjs';
import {captureLabel,isYandexNewsroom,platformLabel} from './catalog.mjs';
import {publicationTime,publicationDay,withinPublicationRange,continuousDays} from './analytics-date.mjs';
import {aggregateGeoPosts, resolvePlace, isSensitiveText} from './maps-geo.mjs';
export const safeUrl = value => {
  try { const u = new URL(value); return ['https:', 'http:'].includes(u.protocol) ? u.href : ''; }
  catch { return ''; }
};
// Social originals are reconstructed from publication identifiers only.
// Never forward a profile route, redirect destination, query or session.
const socialDomains = new Map([
  ['instagram',new Set(['instagram.com','www.instagram.com','m.instagram.com'])],
  ['x',new Set(['x.com','www.x.com','mobile.x.com','twitter.com','www.twitter.com','mobile.twitter.com'])],
  ['facebook',new Set(['facebook.com','www.facebook.com','m.facebook.com','mbasic.facebook.com','web.facebook.com'])]
]);
const reserved = /^(?:me|home|login|accounts|settings|profile|profile\.php|redirect|intent|messages|notifications|logout|auth|account|explore|search|share|dialog|oauth|admin|checkpoint)$/i;
export function originalPostUrl(platform,value) {
  if(typeof value!=='string'||!value||value.length>8192)return '';
  let u;
  try { u=new URL(value); } catch { return ''; }
  if(u.username||u.password||!['http:','https:'].includes(u.protocol))return '';
  const name=String(platform||'').toLowerCase();
  const kind=name==='twitter'?'x':name;
  const domains=socialDomains.get(kind);
  if(!domains)return u.href;
  if(u.port||!domains.has(u.hostname)||/[\s\\\x00-\x1f]/.test(value)||
      !/^https?:\/\//i.test(value)||/\/\.{1,2}(?:\/|$)|%/i.test(value.split(/[?#]/,1)[0]))return '';
  const path=u.pathname;
  if(kind==='instagram'){
    const post=/^\/(?:([A-Za-z0-9_.]{1,30})\/)?(p|reel|reels|tv)\/([A-Za-z0-9_-]{1,64})\/?$/.exec(path);
    if(!post||reserved.test(post[1]||''))return '';
    return 'https://www.instagram.com/'+(post[2]==='reels'?'reel':post[2])+'/'+post[3]+'/';
  }
  if(kind==='x'){
    const post=/^\/(?:([A-Za-z0-9_]{1,15})\/status(?:es)?|i\/web\/status)\/([1-9][0-9]{0,19})(?:\/(?:photo|video)\/[1-4])?\/?$/.exec(path);
    if(!post||reserved.test(post[1]||''))return '';
    const handle=post[1]&&post[1].toLowerCase()!=='i'?post[1]:'i/web';
    return 'https://x.com/'+handle+'/status/'+post[2];
  }
  const base='https://www.facebook.com/';
  const page=/^\/([a-zA-Z0-9.]{1,100})\/(posts|videos)\/([1-9]\d{0,29}|pfbid[A-Za-z0-9]{5,200})\/?$/.exec(path);
  if(page&&!reserved.test(page[1]))return base+page[1]+'/'+page[2]+'/'+page[3];
  const group=/^\/groups\/([A-Za-z0-9._-]{1,100})\/(?:posts|permalink)\/([1-9]\d{0,29})\/?$/.exec(path);
  if(group&&!reserved.test(group[1]))return base+'groups/'+group[1]+'/posts/'+group[2]+'/';
  const reel=/^\/reel\/([1-9]\d{0,29})\/?$/.exec(path);
  if(reel)return base+'reel/'+reel[1];
  const only=key=>u.searchParams.getAll(key).length===1?u.searchParams.get(key):'';
  const numeric=key=>/^[1-9]\d{0,29}$/.test(only(key));
  if(/^\/(?:story|permalink)\.php$/.test(path)&&numeric('id')&&
      /^(?:[1-9]\d{0,29}|pfbid[A-Za-z0-9]{5,200})$/.test(only('story_fbid')))
    return base+'permalink.php?story_fbid='+only('story_fbid')+'&id='+only('id');
  if(/^\/photo(?:\.php|\/)?$/.test(path)&&numeric('fbid'))return base+'photo/?fbid='+only('fbid');
  if(/^\/watch\/?$/.test(path)&&numeric('v'))return base+'watch/?v='+only('v');
  return '';
}

// Preserve a comment anchor only when the underlying publication is safe.
export function originalCommentUrl(platform,value){
  if(!value)return '';
  const kind=String(platform||'').toLowerCase();
  if(!['instagram','facebook'].includes(kind))return originalPostUrl(kind,value);
  let u;
  try { u=new URL(value); } catch { return ''; }
  const comment=kind==='instagram'&&/\/c\/([1-9]\d{0,29})\/?$/.exec(u.pathname);
  if(comment){
    const url=originalPostUrl(kind,value.replace(/\/c\/[1-9]\d{0,29}\/?(?=[?#]|$)/,'/'));
    return url?url+'c/'+comment[1]+'/':'';
  }
  const url=originalPostUrl(kind,value);
  if(!url)return '';
  const result=new URL(url);
  for(const key of (kind==='facebook'?['comment_id','reply_comment_id']:['comment_id'])){
    const values=u.searchParams.getAll(key);
    if(!values.length)continue;
    if(values.length!==1||!/^[1-9]\d{0,29}$/.test(values[0]))return '';
    result.searchParams.set(key,values[0]);
  }
  return result.href;
}
const string = value => typeof value === 'string' ? value : '';
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : 0;
const known = value => Number.isSafeInteger(value) && value >= 0;
const aliases={
  reach:['reach','accounts_reached','unique_reach'],
  views:['views','view_count','viewCount','playCount','play_count','impression_count','viewsCount','views_count','videoViewCount'],
  likes:['likes','like_count','likeCount','diggCount','digg_count','reactions','favorite_count','likesCount','likes_count','reactionsCount','reactions_count'],
  comments:['comments','comments_count','comment_count','commentCount','reply_count','replyCount','commentsCount','repliesCount','replies_count'],
  shares:['shares','shares_count','share_count','shareCount','reposts','repost_count','retweet_count','forwards','repostCount','repostsCount','sharesCount'],
};
function publisherMetric(item,key) {
  // Older archive entries retain provider-specific counter containers.
  // Preserve explicit zeroes and prefer normalized counters over their aliases.
  for(const object of [item,item.engagement,item.stats,item.statistics,item.public_metrics,item.statsV2]){
    if(!object || typeof object!=='object' || Array.isArray(object))continue;
    for(const name of aliases[key]){
      const value=object[name];
      if(known(value))return value;
      if(object===item.statsV2 && typeof value==='string' && /^\d{1,16}$/.test(value) && known(Number(value)))return Number(value);
    }
  }
  return null;
}
// The archive stores small, verified reply excerpts separately from the
// publisher's count. Their IDs also appear as external_id on comment pages.
// Never add all three totals together or turn an empty excerpt into a zero.
export function observedReplies(post,archived,start,end,lastDay) {
  const embedded=Array.isArray(post.public_comments) || Array.isArray(post.instagram_comments);
  if(!embedded && !archived)return 0;
  const published=publicationTime(post.published_at || post.publishedAt);
  const earliest=Math.max(start??-Infinity,Number.isFinite(published)?published:-Infinity);
  const ids=new Set();
  if(archived)for(const [id,at] of archived){
    if(Number.isFinite(at) && at>=earliest && at<=end)ids.add(id);
  }
  if(!embedded || post.capture_mode==='search_preview' || post.source_match==='search_query_only')return ids.size;
  const stamp=value=>typeof value==='number' && Number.isFinite(value)?value*1000:publicationTime(value);
  const observed=stamp(post.observed_at || post.collected_at || post.imported_at);
  for(const rows of [post.public_comments,post.platform==='instagram' && post.instagram_comments]){
    if(!Array.isArray(rows))continue;
    for(const row of rows){
      if(!row || row.sample || row.private || row.public===false || !string(row.text).trim() ||
          (row.platform && row.platform!==post.platform) ||
          (row.post_id && row.post_id!==post.id &&
            !(Array.isArray(post.identity_aliases) && post.identity_aliases.includes(row.post_id))))continue;
      const id=known(row.id) && row.id>0?String(row.id):string(row.id).trim();
      if(!id || id.length>300)continue;
      const raw=row.published_at ?? row.timestamp ?? row.created_at ?? row.collected_at;
      const at=raw==null?observed:stamp(raw);
      if(Number.isFinite(at) && at>=earliest && at<=end &&
          (!lastDay || publicationDay(new Date(at).toISOString())<=lastDay))ids.add(id);
    }
  }
  return ids.size;
}
function metricSummary(posts,originals,now,to) {
  const lastDay=to?.length===10?to:null;
  const end=to&&!lastDay?Math.min(now,Date.parse(to)):now;
  const coverage=()=>({knownPosts:0,totalPosts:posts.length,completePosts:0});
  const views=coverage(),comments=coverage(),interactions=coverage();
  let totalViews=0,totalComments=0,totalInteractions=0;
  // Keep partial counts separate from exact publisher counters and don't
  // create a second copy of a large archive to aggregate three metrics.
  for(const p of posts){
    if(p.viewsKnown){views.knownPosts++;views.completePosts++;totalViews+=p.views;}
    const count=observedReplies(originals.get(p.id),null,null,end,lastDay);
    const floor=count>p.commentsCount, known=p.commentsKnown || floor;
    const replies=floor?count:p.commentsCount;
    if(known){
      comments.knownPosts++;
      if(!floor)comments.completePosts++;
      totalComments+=replies;
    }
    if(p.likesKnown || known){
      interactions.knownPosts++;
      if(!floor && p.engagementKnown)interactions.completePosts++;
      totalInteractions+=p.likes+replies;
    }
  }
  return {metricCoverage:{views,comments,interactions},totalViews:views.knownPosts?totalViews:null,
    totalComments:comments.knownPosts?totalComments:null,totalInteractions:interactions.knownPosts?totalInteractions:null};
}
// Rank all matching rows before returning only the visible entries to WASM.
function dsnsRankings(posts){
  const groups=new Map(),topPosts=[];
  const engagement=p=>p.likes+p.commentsCount;
  for(const p of posts){
    const {sourceId,sourceName,platform}=p;
    const key=platform+':'+(sourceId||sourceName);
    let source=groups.get(key);
    if(!source){source={sourceId,sourceName,platform,count:0};groups.set(key,source);}
    source.count++;
    if(!p.engagementKnown)continue;
    let rank=0;
    while(rank<topPosts.length&&engagement(topPosts[rank])>=engagement(p))rank++;
    if(rank<5){topPosts.splice(rank,0,p);if(topPosts.length>5)topPosts.pop();}
  }
  const topSources=[...groups.values()].sort((a,b)=>b.count-a.count||
    a.platform.localeCompare(b.platform)||a.sourceId.localeCompare(b.sourceId)).slice(0,8);
  return {topSources,topPosts};
}

function sourceIdentity(item,url,sourceUrl,name) {
  if(item.source_id||sourceUrl||name)return string(item.source_id)||sourceUrl||name;
  if(!url)return '';
  const u=new URL(url), parts=u.pathname.split('/').filter(Boolean);
  if(['t.me','telegram.me'].includes(u.hostname))return parts[0]?u.hostname+'/'+(parts[0]==='s'?parts[1]:parts[0]):'';
  if(['rss','web','website'].includes(item.platform))return u.hostname;
  return '';
}
function collectionProvider(item) {
  const raw = string(item.provider || item.capture_mode || item.tool).toLowerCase();
  if (raw === 'apify') return 'apify';
  if (raw === 'oracle' || raw === 'crawlee_cloud') return 'oracle';
  return 'native';
}
function postImage(item) {
  const files = Array.isArray(item.files) ? item.files : [];
  for (const file of files) {
    const href = safeUrl(file?.url || file?.href || '');
    if (href) return href;
  }
  const media = Array.isArray(item.media_urls) ? item.media_urls : [];
  for (const entry of media) {
    const href = safeUrl(entry);
    if (!href) continue;
    try {
      const u = new URL(href);
      if (/\/pixel(?:[/?#]|$)/i.test(u.pathname)) continue;
      if (/\.(?:jpe?g|png|webp|gif|avif)(?:$|\?)/i.test(u.pathname) || /(?:fbcdn|cdninstagram|twimg|tiktokcdn|userapi|okcdn|ggpht|ytimg)/i.test(u.hostname)) {
        return href;
      }
    } catch { /* ignore */ }
  }
  return safeUrl(item.image_url || item.thumbnail_url || '');
}
function projectedPost(item,source){
  const {id,platform,origin,published_at,views,likes,comments}=item;
  const name=item.source_name||source.name||'';
  const sourceId=item.source_id||sourceIdentity(item,safeUrl(item.url),safeUrl(item.source_url),name);
  return {id,platform,origin:['dsns','general'].includes(origin)?origin:'unknown',
    sourceId,sourceName:name||platform,region:item.region||source.region||'',category:item.category||source.category||'',
    publicationAt:published_at,publishedAt:published_at,publicationDay:publicationDay(published_at),
    text:item.text,title:'',imageUrl:'',keywords:[],views:views??0,likes:likes??0,commentsCount:comments??0,
    viewsKnown:views!==null,likesKnown:likes!==null,commentsKnown:comments!==null,engagementKnown:likes!==null&&comments!==null};
}
export function toPost(item) {
  const views=publisherMetric(item,'views'),likes=publisherMetric(item,'likes'),comments=publisherMetric(item,'comments'),shares=publisherMetric(item,'shares');
  const reach=publisherMetric(item,'reach');
  const url = originalPostUrl(item.platform,item.url), sourceUrl = safeUrl(item.source_url);
  const name = string(item.source_name);
  let text = string(item.text)||string(item.content);
  const capture=captureLabel(item);
  if (capture) text = text ? capture+'\n\n'+text : capture;
  if (item.source_match === 'search_query_only') text = 'Авторство не підтверджено.\n\n' + text;
  const provider = collectionProvider(item);
  const published = string(item.published_at)||string(item.publishedAt);
  return {
    id: item.id, platform: item.platform, origin: ['general','dsns'].includes(item.origin) ? item.origin : 'unknown',
    sourceId: sourceIdentity(item,url,sourceUrl,name),
    sourceName: name || string(item.sourceName) || item.platform, region: string(item.region),
    category:string(item.category), language:string(item.language), keywords:Array.isArray(item.keywords)?item.keywords:[],
    publishedAt: published,
    discoveredAt: string(item.discovered_at) || string(item.observed_at) || string(item.discoveredAt) || string(item.collectedAt),
    publicationAt: published,
    publicationDay: publicationDay(published),
    reach:reach??0,reachKnown:reach!==null,
    text, title: string(item.title), url, imageUrl: postImage(item), mentionTone: '',
    textMayBeTruncated: item.text_may_be_truncated === true || Boolean(capture) || item.capture_mode==='public_article_excerpt',
    provider,
    likes:count(likes),views:count(views),commentsCount:count(comments),shares:count(shares),
    viewsKnown:known(views),likesKnown:known(likes),commentsKnown:known(comments),sharesKnown:known(shares),engagementKnown:known(likes)&&known(comments),
  };
}
// Opaque, filter-scoped keyset; an undated original uses its recorded discovery.
const cursorText=value=>String(value??'').normalize('NFC').toLowerCase();
// Address aliases are search hints only. Keep the publisher's name, text,
// source identity, dates and ranking unchanged, even in feed-only previews.
const profileAddress=Symbol('profileAddress');
const profilePatterns=new Map([
  ['telegram',/^https?:\/\/(?:t\.me|telegram\.me)\/(?:s\/)?(\w{3,64})(?:\/\d+)?\/?(?:[?#].*)?$/i],
  ['x',/^https?:\/\/(?:www\.)?(?:x|twitter)\.com\/(\w+)(?:\/status\/\d+)?\/?(?:[?#].*)?$/i],
  ['facebook',/^https?:\/\/(?:(?:www|m)\.)?facebook\.com\/([\w.]+)(?:\/posts\/[\w-]+)?\/?(?:[?#].*)?$/i],
  ['instagram',/^https?:\/\/(?:www\.)?instagram\.com\/([\w.]+)\/?(?:[?#].*)?$/i],
]);
const profileNames=new Map([
  ['telegram:lachentyt','Лачен пише'],['telegram:ssternenko','Сергій Стерненко'],
  ['x:sternenko','Сергій Стерненко'],['facebook:sternenko','Сергій Стерненко'],
  ['instagram:s_sternenko','Сергій Стерненко'],
]);
function profileAliases(platform,url){
  const handle=profilePatterns.get(platform)?.exec(url)?.[1].toLowerCase();
  if(!handle)return '';
  const channel=platform==='telegram'?'\nhttps://t.me/'+handle:'';
  return '@'+handle+'\n'+(profileNames.get(platform+':'+handle)||'')+channel;
}
function matchesProfile(post,search){
  const address=post[profileAddress];
  if(address===undefined)return false;
  const aliases=cursorText(profileAliases(post.platform,address||post.url));
  if(search.startsWith('@'))return aliases.startsWith(search+'\n');
  return aliases.includes(search) ||
    Boolean(address&&/^https?:\/\//i.test(address)&&cursorText(address.split(/[?#]/,1)[0]).includes(search));
}
function cursorTime(post) {
  const time=post.publicationAt || (post.url && post.discoveredAt);
  const ms=publicationTime(time);
  if(!Number.isFinite(ms))return null;
  // Drive's bounded writer selects in exact microseconds, not rounded JS
  // milliseconds. Preserve that precision before ordering/encoding the key.
  const fraction=time.match(/\.(\d+)(?:Z|[+-]\d{2}:\d{2})$/)?.[1]||'';
  const micros=ms*1000+Number(fraction.slice(3,6).padEnd(3,'0'));
  return Number.isSafeInteger(micros)?micros:null;
}
const keyOf=post=>[cursorTime(post),post.id];
function compareKeys([a,idA],[b,idB]) {
  if(a!==b)return a===null?1:b===null?-1:b-a;
  // SQLite BINARY compares UTF-8, whose lexicographic order is code-point
  // order. ASCII (normal source IDs) never takes the Unicode fallback.
  let ids=idA<idB?-1:idA>idB?1:0;
  if(ids&&/[\uD800-\uDFFF]/.test(idA+idB)){
    const left=[...idA],right=[...idB];
    ids=left.length-right.length;
    for(let i=0;i<Math.min(left.length,right.length);i++){
      const diff=left[i].codePointAt(0)-right[i].codePointAt(0);
      if(diff){ids=diff;break;}
    }
  }
  return a===null?ids:-ids;
}
function packCursor(value){
  return btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(value))))
    .replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
}
function readCursor(token,scope){
  if(!/^[A-Za-z0-9_-]{1,4096}$/.test(token))return null;
  try{
    const [,bound,time,id]=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(
      Uint8Array.from(atob(token.replaceAll('-','+').replaceAll('_','/')),c=>c.charCodeAt(0))));
    const key=[time,id];
    if(bound===scope&&(time===null||Number.isSafeInteger(time))&&typeof id==='string'&&id.length>0&&
       packCursor([2,scope,...key])===token)return key;
  }catch{/* Malformed or stale filter scope. */}
  return null;
}
function cursorPage(rows,q,filterKey,saved,cache,estimated){
  const search=cursorText(q.get('search')).trim();
  const origin=q.get('origin');
  const publisherOnly=search==='@lachentyt'||search==='@ssternenko';
  const scope=JSON.stringify([filterKey,saved,search]);
  const token=q.get('cursor');
  const anchor=token?readCursor(token,scope):null;
  if(token&&!anchor)return {posts:[],nextCursor:null,totalMatched:0,error:'invalid_cursor'};
  const raw=q.get('limit');
  const limit=raw&&/^\d{1,3}$/.test(raw)?Math.max(1,Math.min(50,Number(raw))):50;
  if(!cache.has(scope)){
    const ordered=rows.filter(p=>p.id&&(!saved||[p.title,p.text,...p.keywords].some(text=>String(text).normalize('NFC').toLocaleLowerCase().includes(saved)))&&(!search||(publisherOnly?p.platform==='telegram'&&matchesProfile(p,search):(origin==='dsns'
      ?[p.text,p.sourceName,p.region]:[p.text,p.title,p.sourceName])
      .some(v=>cursorText(v).includes(search))||matchesProfile(p,search)))).map(p=>({p,key:estimated.has(p.id)?[null,p.id]:keyOf(p)}))
      .sort((a,b)=>compareKeys(a.key,b.key));
    if(cache.size>=8)cache.delete(cache.keys().next().value);
    cache.set(scope,ordered);
  }
  const ordered=cache.get(scope);
  let lo=0,hi=ordered.length;
  if(anchor)while(lo<hi){
    const mid=(lo+hi)>>>1;
    if(compareKeys(ordered[mid].key,anchor)<=0)lo=mid+1;
    else hi=mid;
  }
  const page=ordered.slice(lo,lo+limit);
  return {posts:page.map(row=>row.p),totalMatched:ordered.length,
    nextCursor:lo+page.length<ordered.length?packCursor([2,scope,...page.at(-1).key]):null};
}
// The same publication can be observed in both feeds. Explicit aliases
// may arrive on a later page and join two earlier groups. Resolve links
// before dates or origins. Keep an original row for TypeSafe verification.
export function uniqueArchivePosts(items,onIdentity) {
  const links=new Map(), selected=new Map();
  const valid=id=>typeof id==='string' && id.trim().length>0;
  const key=(row,id)=>row.platform+':'+id;
  const root=id=>{
    let parent=id;
    while(links.has(parent))parent=links.get(parent);
    while(id!==parent){
      const next=links.get(id);
      links.set(id,parent);
      id=next;
    }
    return parent;
  };
  for(const row of items){
    if(row.sample || !valid(row.id) || !Array.isArray(row.identity_aliases) || isYandexNewsroom(row))continue;
    const group=root(key(row,row.id));
    for(const alias of row.identity_aliases){
      if(!valid(alias))continue;
      const other=root(key(row,alias));
      if(other!==group)links.set(other,group);
    }
  }
  for(const row of items){
    if(row.sample || !valid(row.id) || isYandexNewsroom(row))continue;
    const id=root(key(row,row.id)), prior=selected.get(id);
    // Prefer newer observations. Break ties in archive order.
    if(prior && Date.parse(prior.observed_at)>Date.parse(row.observed_at))continue;
    selected.set(id,row);
  }
  if(onIdentity){
    for(const [id,row] of selected)onIdentity(id,row);
    for(const id of links.keys())onIdentity(id,selected.get(root(id)));
  }
  return [...selected.values()];
}

export function createWorkspaceData(snapshot, analysis = null, registered = [], published = null, preferences = {}) {
  const orderTime = value => {
    const time = Date.parse(value);
    return Number.isFinite(time) ? time : -Infinity;
  };
  const newest = field => (a,b) => orderTime(b[field]) - orderTime(a[field]);
  const unitIndex=createDsnsUnitIndex(registered);
  const registry=new Map(registered.map(r=>[r.platform+':'+r.id,r]));
  const unique = uniqueArchivePosts(snapshot.items);
  const compact=snapshot.projection===true && snapshot.items.every(row=>projectedRow(row));
  const posts = unique.map(item=>{
    const source=registry.get(item.platform+':'+item.source_id)||{};
    // Compact rows already have normalized counters. Avoid materializing
    // media metadata or sorting the whole archive just to aggregate it.
    const post=compact?projectedPost(item,source):toPost({...item,source_name:item.source_name||source.name,category:item.category||source.category,
      region:item.region||source.region});
    if(!compact&&item.source_match!=='search_query_only'&&item.capture_mode!=='search_preview')
      post[profileAddress]=string(item.source_url)||string(source.url);
    if(post.origin==='dsns')post.dsnsUnit=unitIndex.forPost(item);
    return post;
  });
  if(!compact)posts.sort(newest('publishedAt'));
  for (const p of posts) {
    const a = assessment(analysis,p.id);
    p.mentionTone = {positive:'praise',negative:'criticism',neutral:'other'}[a?.sentiment?.value] || '';
  }
  // Keep these filters usable before either the registry or a first post arrives.
  // A tab requests its own verified feed without creating a source or post.
  const availablePlatforms = new Set(['facebook','instagram','vk','x','max','rutube','yandex']);
  for (const list of [posts,registered]) for (const row of list) availablePlatforms.add(row.platform);
  const platforms = [...availablePlatforms].sort()
    .map(id => ({id,label:platformLabel(id)}));
  const regions = [...new Set(posts.map(p => p.region).filter(Boolean))].sort().map(name => ({name}));
  const sourceMap = new Map();
  if(!compact)for(const r of registered) {
    if(isYandexNewsroom(r))continue;
    const id=r.platform+':'+r.id;
    sourceMap.set(id,{id,name:r.name,url:r.url,platform:r.platform,region:r.region || '',origin:r.origin,
      searchAliases:profileAliases(r.platform,r.url),
      status:r.enabled===false?'inactive':'active',postCountTotal:0,postCount24h:0,lastPostAt:''});
  }
  if(!compact)for (const p of posts) {
    const key = p.platform + ':' + p.sourceId;
    const freshness = p.publishedAt || p.discoveredAt;
    if (!sourceMap.has(key)) sourceMap.set(key, {id:key, name:p.sourceName, platform:p.platform, region:p.region, origin:p.origin, status:'active', postCountTotal:0, postCount24h:0, lastPostAt:freshness, url:'',
      searchAliases:p[profileAddress]===undefined?'':profileAliases(p.platform,p[profileAddress]||p.url)});
    const s = sourceMap.get(key); s.postCountTotal++;
    if(!s.lastPostAt || Date.parse(freshness) > Date.parse(s.lastPostAt)) s.lastPostAt=freshness;
    if (Date.now() - Date.parse(freshness) <= 86400000 && Date.parse(freshness) <= Date.now()) s.postCount24h++;
  }
  let originals;
  const matchCache = new Map();
  const encoded = new Map();
  const cursorCache = new Map();
  const estimated=new Set(unique.filter(p=>p.published_at_is_estimated||['estimated','approximate'].includes(p.published_at_precision)).map(p=>p.id));
  // Analytics can reuse the normalized full archive without changing the
  // feed's mentionTone, the workspace scores or another tab's cached data.
  let analyticsScores=analysis;
  response.replaceAnalyticsScores=value=>{
    analyticsScores=value;
    for(const key of encoded.keys())if(key.includes('\n/api/analytics/summary'))encoded.delete(key);
  };
  return response;
  function response(path) {
    const cacheKey = new Date().toISOString().slice(0, 10) + '\n' + path;
    if (encoded.has(cacheKey)) return encoded.get(cacheKey);
    const payload = respond(path);
    if (encoded.size >= 32) encoded.delete(encoded.keys().next().value);
    encoded.set(cacheKey, payload);
    return payload;
  }
  function respond(path) {
    const u = new URL(path, 'https://argus.invalid'), q = u.searchParams;
    if(compact&&!['/api/analytics/summary','/fixtures/regions.json'].includes(u.pathname))
      return JSON.stringify({status:503,body:{error:'Доступно лише в аналітиці.'}});
    if(u.pathname==='/api/dsns/units')return JSON.stringify({status:200,body:{dsnsUnits:unitIndex.options}});
    const now=Date.now();
    const keyword=(q.get('keyword')||'').normalize('NFC').toLowerCase();
    const generalFeed=q.get('origin')==='general' && (u.pathname==='/api/posts' ||
      (u.pathname==='/api/analytics/summary' && q.get('includeUnmarked')==='1'));
    const unit=q.get('origin')==='dsns'?(q.get('unit')||''):'';
    // Scope the resource feed before pagination without changing shared analytics.
    const resources=u.pathname==='/api/posts'&&q.get('origin')==='dsns'&&q.get('view')==='resources';
    const filterKey=[resources?'dsns-resources':generalFeed?'posts':'',q.get('origin')||'',q.get('platform')||'',q.get('region')||'',q.get('category')||'',keyword,q.get('from')||'',q.get('to')||''].concat(unit?[unit]:[]).join('\0');
    if(u.pathname==='/fixtures/regions.json')return JSON.stringify({status:200,body:{regions,dsnsUnits:unitIndex.options,
      platforms,categories:[...new Set(posts.map(p=>p.category).filter(Boolean))].sort()}});
    let match=matchCache.get(filterKey);
    if(!match){
      match = posts.filter(p =>
        (!resources || p.platform!=='rutube') &&
        (!['dsns','general'].includes(q.get('origin')) || p.origin === q.get('origin') || generalFeed && p.origin==='unknown') &&
        (!q.get('platform') || q.get('platform') === 'all' || p.platform === q.get('platform')) &&
        (!unit || p.dsnsUnit===unit) &&
        (!q.get('region') || p.region === q.get('region')) &&
        (!q.get('category') || q.get('category')==='all' || p.category===q.get('category')) &&
        (!keyword || [p.title,p.text,...p.keywords].some(text=>String(text).normalize('NFC').toLowerCase().includes(keyword))) &&
        withinPublicationRange(p.publicationAt,q.get('from'),q.get('to'),now,p.publicationDay));
      if(matchCache.size>=24)matchCache.delete(matchCache.keys().next().value);
      matchCache.set(filterKey, match);
    }
    let body;
    switch (u.pathname) {
      case '/api/posts': case '/fixtures/posts.json': {
        const saved=String(preferences.feedKeyword||'').normalize('NFC').toLocaleLowerCase();
        if(u.pathname==='/api/posts'&&q.get('pagination')==='cursor'&&['general','dsns','all'].includes(q.get('origin'))){
          body=cursorPage(match,q,filterKey,saved,cursorCache,estimated);break;
        }
        const filtered=saved?match.filter(p=>[p.title,p.text,...p.keywords].some(text=>String(text).normalize('NFC').toLocaleLowerCase().includes(saved))):match;
        const ordered=q.get('sort')==='discovered_at'?filtered.slice().sort(newest('discoveredAt')):filtered;
        body = {posts: ordered}; break;
      }
      case '/api/platforms': case '/fixtures/platforms.json': body = {platforms:[{id:'all',label:'Усі'},...platforms]}; break;
      case '/api/sources': body = {sources:[...sourceMap.values()]}; break;
      case '/api/maps/geo': {
        const cacheKey='geo\0'+filterKey+'\0'+(q.get('limit')||'');
        if(matchCache.has(cacheKey)){body=matchCache.get(cacheKey);break;}
        const aggregated = aggregateGeoPosts(match, {maxPoints: Math.min(250, Number(q.get('limit')) || 250)});
        body = {
          ...aggregated,
          generatedAt: snapshot.updated_at || null,
          totalMatched: match.length,
          note: 'Лише публікації з підтвердженим регіоном. Невідомі місця не отримують координат.',
        };
        matchCache.set(cacheKey, body);
        break;
      }
      case '/api/maps/geo/posts': {
        const region = String(q.get('region') || '');
        const limit = Math.min(60, Math.max(1, Number(q.get('limit')) || 30));
        const cacheKey='posts\0'+filterKey+'\0'+region+'\0'+limit;
        if(matchCache.has(cacheKey)){body=matchCache.get(cacheKey);break;}
        const matched = match.filter((p) => {
          const sensitive = isSensitiveText(p.title, p.text, p.category);
          const place = resolvePlace(p.region, {sensitive});
          return place && place.id === region;
        });
        const rows = matched.slice(0, limit).map((p) => ({
          id: p.id,
          title: p.title || p.text.slice(0, 160),
          platform: p.platform,
          origin: p.origin,
          category: p.category,
          region: p.region,
          publishedAt: p.publishedAt,
          url: p.url,
          sourceName: p.sourceName,
        }));
        body = {region, posts: rows, total: matched.length};
        matchCache.set(cacheKey, body);
        break;
      }
      case '/api/analytics/summary': {
        originals??=new Map(unique.map(p=>[p.id,p]));
        // A prepared summary can have the right total but a different day
        // for a revised post. Use the matched rows' Kyiv dates for both charts.
        const days=new Map();
        let undatedPosts=0;
        for(const {publicationDay:date} of match){
          if(date)days.set(date,(days.get(date)||0)+1);
          else undatedPosts++;
        }
        const postsByDay=continuousDays(days,q.get('from'),q.get('to'));
        const key=JSON.stringify([q.get('origin')||'',q.get('platform')==='all'?'':q.get('platform')||'',q.get('region')||'',q.get('category')==='all'?'':q.get('category')||'']);
        const prepared=!generalFeed&&!unit&&!q.get('from')&&!q.get('to')&&!keyword && published?.summaries?.[key];
        // Recompute stale groupings after resolving aliases.
        if(prepared && prepared.totalPosts===match.length &&
          Array.isArray(prepared.postsByDay) && Array.isArray(prepared.platformBreakdown) &&
          prepared.postsByDay.reduce((n,d)=>n+d.posts,prepared.undatedPosts)===match.length &&
          prepared.platformBreakdown.reduce((n,d)=>n+d.count,0)===match.length) {
          body=structuredClone(prepared);
          body.aggregation={mode:'cloud',generatedAt:published.generated_at};
        }else{
          const byPlatform = new Map(), byRegion = new Map();
          for (const p of match) {
            byPlatform.set(p.platform, (byPlatform.get(p.platform) || 0) + 1);
            if (p.region) byRegion.set(p.region, (byRegion.get(p.region) || 0) + 1);
          }
          body = {
            platformBreakdown:[...byPlatform].map(([platform,count])=>({platform,count})).sort((a,b)=>b.count-a.count||a.platform.localeCompare(b.platform)),
            regionBreakdown:[...byRegion].map(([region,count])=>({region,count})),
            aggregation:{mode:'verified_archive',generatedAt:snapshot.updated_at||null}};
        }
        Object.assign(body,metricSummary(match,originals,now,q.get('to')),analyticsPostTone(match,originals,postsByDay),{
          postsByDay,undatedPosts,totalPosts:match.length,
          uniqueSources:new Set(match.filter(p=>p.sourceId).map(p=>p.platform+':'+p.sourceId)).size});
        enrichSummary(body,match,analyticsScores);
        break;
      }
      default: return JSON.stringify({status:503,body:{error:'Цей розділ ще не підключений до хмарних даних.'}});
    }
    if(u.pathname==='/api/analytics/summary'){
      if(compact)body.projection=true;
      if(snapshot.partial)body.partial=true;
      if(q.get('origin')==='dsns')Object.assign(body,dsnsRankings(match));
    }
    return JSON.stringify({status:200,body});
  }
}
