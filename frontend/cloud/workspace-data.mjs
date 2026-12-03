// Translate the verified private snapshot into the existing Argus UI contract.
// No fixtures, remote images, or invented engagement/sentiment data.
import {assessment,enrichSummary} from './analysis.mjs';
import {captureLabel} from './catalog.mjs';
import {publicationDay,publicationTime,withinPublicationRange,continuousDays} from './analytics-date.mjs';
import {aggregateGeoPosts, resolvePlace, isSensitiveText} from './maps-geo.mjs';
export const safeUrl = value => {
  try { const u = new URL(value); return ['https:', 'http:'].includes(u.protocol) ? u.href : ''; }
  catch { return ''; }
};
const string = value => typeof value === 'string' ? value : '';
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : 0;
const known = value => Number.isSafeInteger(value) && value >= 0;
const aliases={views:['views','view_count','viewCount','playCount','play_count','impression_count'],likes:['likes','like_count','likeCount','diggCount','digg_count','reactions','reaction_count','favorite_count'],comments:['comments','comments_count','comment_count','commentCount','reply_count','replyCount'],shares:['shares','shares_count','share_count','shareCount','reposts','repost_count','retweet_count','forwards']};
function numericMetric(value) {
  if (typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= Number.MAX_SAFE_INTEGER) return Math.trunc(value);
  if (typeof value === 'string' && /^\d{1,15}$/.test(value)) return Number(value);
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    for (const key of ['total', 'total_count', 'count']) {
      if (typeof value[key] !== 'object') {
        const total = numericMetric(value[key]);
        if (total !== null) return total;
      }
    }
    let sum = 0, any = false;
    for (const part of Object.values(value)) {
      if (part && typeof part === 'object') continue;
      const n = numericMetric(part);
      if (n === null) continue;
      sum += n; any = true;
    }
    if (any && Number.isSafeInteger(sum)) return sum;
  }
  return null;
}
function publisherMetric(item,key) {
  const bags = [item, item.engagement, item.stats, item.statistics, item.public_metrics, item.statsV2].filter(v => v && typeof v === 'object');
  for (const object of bags) for (const name of aliases[key]) {
    const n = numericMetric(object[name]);
    if (n !== null) return n;
  }
  if (key === 'comments') {
    for (const name of ['public_comments', 'instagram_comments']) {
      if (Array.isArray(item[name]) && item[name].length) return item[name].length;
    }
  }
  return null;
}
function metricSummary(posts) {
  const metricCoverage={}, result={metricCoverage};
  for(const [name,out,value,has,complete] of [
    ['views','totalViews',p=>p.views,p=>p.viewsKnown,p=>p.viewsKnown],
    ['comments','totalComments',p=>p.commentsCount,p=>p.commentsKnown,p=>p.commentsKnown],
    ['interactions','totalInteractions',p=>p.likes+p.commentsCount,p=>p.likesKnown||p.commentsKnown,p=>p.engagementKnown]]) {
    const rows=posts.filter(has);
    result[out]=rows.length?rows.reduce((n,p)=>n+value(p),0):null;
    metricCoverage[name]={knownPosts:rows.length,totalPosts:posts.length,completePosts:posts.filter(complete).length};
  }
  return result;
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
const IMAGE_EXT = /\.(?:jpe?g|png|webp|gif|avif)(?:$|[?#])/i;
const VIDEO_EXT = /\.(?:mp4|webm|mov|m4v)(?:$|[?#])/i;
const IMAGE_HOST = /(^|\.)(?:fbcdn\.net|cdninstagram\.com|twimg\.com|tiktokcdn\.com|tiktokcdn-us\.com|userapi\.com|okcdn\.ru|ggpht\.com|ytimg\.com|googleusercontent\.com|telesco\.pe|cdn-telegram\.org)$/i;
function mediaKind(href) {
  let u;
  try { u = new URL(href); } catch { return ''; }
  if (!['https:', 'http:'].includes(u.protocol) || /\/pixel(?:[/?#]|$)/i.test(u.pathname)) return '';
  if (VIDEO_EXT.test(u.pathname)) return 'video';
  if (IMAGE_EXT.test(u.pathname) || /\/media(?:\/|$)/i.test(u.pathname)) return 'image';
  return IMAGE_HOST.test(u.hostname.replace(/^www\./, '')) ? 'image' : '';
}
function youtubePoster(value) {
  const href = safeUrl(value);
  if (!href) return '';
  try {
    const u = new URL(href);
    const host = u.hostname.replace(/^www\./, '');
    let id = '';
    if (host === 'youtu.be') id = u.pathname.split('/').filter(Boolean)[0] || '';
    else if (host === 'youtube.com' || host === 'm.youtube.com') {
      if (u.pathname === '/watch') id = u.searchParams.get('v') || '';
      else {
        const parts = u.pathname.split('/').filter(Boolean);
        if (parts[0] === 'shorts' || parts[0] === 'embed') id = parts[1] || '';
      }
    }
    return /^[\w-]{11}$/.test(id) ? `https://i.ytimg.com/vi/${id}/hqdefault.jpg` : '';
  } catch { return ''; }
}
function archivedMedia(files) {
  const ranked = [];
  for (const file of Array.isArray(files) ? files : []) {
    const name = string(file?.name);
    const kind = VIDEO_EXT.test(name) ? 'video' : (IMAGE_EXT.test(name) ? 'image' : '');
    const id = string(file?.drive_id);
    const sha = string(file?.sha256);
    const size = file?.size;
    if (!kind || !/^[A-Za-z0-9_-]{10,200}$/.test(id) || !/^[a-f0-9]{64}$/.test(sha) || !Number.isSafeInteger(size) || size < 1 || size > 8 * 1024 * 1024) continue;
    ranked.push({mediaDriveId: id, mediaSha: sha, mediaName: name, mediaSize: size, mediaKind: kind});
  }
  return ranked.find(row => row.mediaKind === 'image') || ranked.find(row => row.mediaKind === 'video') || null;
}
export function postMedia(item) {
  let imageUrl = '', videoUrl = '';
  const urls = [];
  const push = value => {
    const href = safeUrl(typeof value === 'string' ? value : (value?.url || value?.href || value?.src || ''));
    if (href) urls.push(href);
  };
  for (const file of Array.isArray(item.files) ? item.files : []) push(file);
  for (const entry of [...(Array.isArray(item.media_urls) ? item.media_urls : []), ...(Array.isArray(item.media) ? item.media : [])]) push(entry);
  for (const key of ['image_url', 'thumbnail_url', 'thumbnail', 'thumb_url', 'preview_url', 'display_url', 'photo_url']) push(item[key]);
  for (const href of urls) {
    const kind = mediaKind(href);
    if (kind === 'image' && !imageUrl) imageUrl = href;
    else if (kind === 'video' && !videoUrl) videoUrl = href;
  }
  if (!imageUrl) imageUrl = youtubePoster(item.url) || youtubePoster(videoUrl);
  const archived = imageUrl || videoUrl ? null : archivedMedia(item.files);
  return {imageUrl, videoUrl, ...(archived || {})};
}
export function visibleFeedPost(post) {
  const text = `${post?.title || ''} ${post?.text || ''}`.replace(/\s+/g, ' ').trim();
  return Boolean(text || post?.imageUrl || post?.videoUrl || post?.mediaDriveId);
}
export function toPost(item) {
  const views=publisherMetric(item,'views'),likes=publisherMetric(item,'likes'),comments=publisherMetric(item,'comments'),shares=publisherMetric(item,'shares');
  const url = safeUrl(item.url), sourceUrl = safeUrl(item.source_url);
  const name = string(item.source_name);
  let text = string(item.text)||string(item.content);
  const capture=captureLabel(item);
  if (capture) text = text ? capture+'\n\n'+text : capture;
  if (item.source_match === 'search_query_only') text = 'Авторство не підтверджено.\n\n' + text;
  const provider = collectionProvider(item);
  const published = string(item.published_at)||string(item.publishedAt);
  const media = postMedia(item);
  return {
    id: item.id, platform: item.platform, origin: ['general','dsns'].includes(item.origin) ? item.origin : 'unknown',
    sourceId: sourceIdentity(item,url,sourceUrl,name),
    sourceName: name || string(item.sourceName) || item.platform, region: string(item.region),
    category:string(item.category), language:string(item.language), keywords:Array.isArray(item.keywords)?item.keywords:[],
    publishedAt: published,
    discoveredAt: string(item.discovered_at) || string(item.observed_at) || string(item.discoveredAt) || string(item.collectedAt),
    publicationAt: published,
    publicationDay: publicationDay(published),
    text, title: string(item.title), url, imageUrl: media.imageUrl, videoUrl: media.videoUrl || '',
    mediaDriveId: media.mediaDriveId || '', mediaSha: media.mediaSha || '', mediaName: media.mediaName || '', mediaSize: media.mediaSize || 0,
    mentionTone: '',
    provider,
    likes:count(likes),views:count(views),commentsCount:count(comments),shares:count(shares),
    viewsKnown:known(views),likesKnown:known(likes),commentsKnown:known(comments),sharesKnown:known(shares),engagementKnown:known(likes)&&known(comments),
  };
}
export function createWorkspaceData(snapshot, analysis = null, registered = [], published = null, preferences = {}) {
  const orderTime = value => {
    const strict = publicationTime(value);
    if (Number.isFinite(strict)) return strict;
    if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) {
      const parsed = Date.parse(value);
      if (Number.isFinite(parsed)) return parsed;
    }
    return null;
  };
  const newest = field => (a, b) => {
    const ta = orderTime(a[field]), tb = orderTime(b[field]);
    if (ta === tb) return 0;
    if (ta === null) return 1;
    if (tb === null) return -1;
    return tb - ta;
  };
  const registry=new Map(registered.map(r=>[r.platform+':'+r.id,r]));
  const posts = [...new Map(snapshot.items.filter(p => !p.sample).map(p=>[p.id,p])).values()].map(item=>{
    const source=registry.get(item.platform+':'+item.source_id)||{};
    return toPost({...item,source_name:item.source_name||source.name,category:item.category||source.category,
      region:item.region||source.region});
  }).sort(newest('publishedAt'));
  for (const p of posts) {
    const a = assessment(analysis,p.id);
    p.mentionTone = {positive:'praise',negative:'criticism',neutral:'other'}[a?.sentiment?.value] || '';
  }
  const platforms = [...new Set([...posts,...registered].map(p => p.platform))].sort().map(id => ({id, label: id === 'rss' ? 'RSS' : id[0].toUpperCase() + id.slice(1)}));
  const regions = [...new Set(posts.map(p => p.region).filter(Boolean))].sort().map(name => ({name}));
  const sourceMap = new Map();
  for(const r of registered) {
    const id=r.platform+':'+r.id;
    sourceMap.set(id,{id,name:r.name,url:r.url,platform:r.platform,region:r.region || '',origin:r.origin,
      status:r.enabled===false?'inactive':'active',postCountTotal:0,postCount24h:0,lastPostAt:''});
  }
  for (const p of posts) {
    const key = p.platform + ':' + p.sourceId;
    const freshness = p.publishedAt || p.discoveredAt;
    if (!sourceMap.has(key)) sourceMap.set(key, {id:key, name:p.sourceName, platform:p.platform, region:p.region, origin:p.origin, status:'active', postCountTotal:0, postCount24h:0, lastPostAt:freshness, url:''});
    const s = sourceMap.get(key); s.postCountTotal++;
    if(!s.lastPostAt || Date.parse(freshness) > Date.parse(s.lastPostAt)) s.lastPostAt=freshness;
    if (Date.now() - Date.parse(freshness) <= 86400000 && Date.parse(freshness) <= Date.now()) s.postCount24h++;
  }
  const matchCache = new Map();
  const encoded = new Map();
  return function response(path) {
    const cacheKey = new Date().toISOString().slice(0, 10) + '\n' + path;
    if (encoded.has(cacheKey)) return encoded.get(cacheKey);
    const payload = respond(path);
    if (encoded.size >= 32) encoded.delete(encoded.keys().next().value);
    encoded.set(cacheKey, payload);
    return payload;
  };
  function respond(path) {
    const u = new URL(path, 'https://argus.invalid'), q = u.searchParams;
    const now=Date.now();
    const keyword=(q.get('keyword')||'').normalize('NFC').toLowerCase();
    const filterKey=[q.get('origin')||'',q.get('platform')||'',q.get('region')||'',q.get('category')||'',keyword,q.get('from')||'',q.get('to')||''].join('\0');
    let match=matchCache.get(filterKey);
    if(!match){
      match = posts.filter(p =>
        (!['dsns','general'].includes(q.get('origin')) || p.origin === q.get('origin')) &&
        (!q.get('platform') || q.get('platform') === 'all' || p.platform === q.get('platform')) &&
        (!q.get('region') || p.region === q.get('region')) &&
        (!q.get('category') || q.get('category')==='all' || p.category===q.get('category')) &&
        (!keyword || [p.title,p.text,...p.keywords].some(text=>String(text).normalize('NFC').toLowerCase().includes(keyword))) &&
        withinPublicationRange(p.publicationAt,q.get('from'),q.get('to'),now));
      matchCache.set(filterKey, match);
    }
    let body;
    switch (u.pathname) {
      case '/api/posts': case '/fixtures/posts.json': {
        const saved=String(preferences.feedKeyword||'').normalize('NFC').toLocaleLowerCase();
        const filtered=saved?match.filter(p=>[p.title,p.text,...p.keywords].some(text=>String(text).normalize('NFC').toLocaleLowerCase().includes(saved))):match;
        const ordered=q.get('sort')==='discovered_at'?filtered.slice().sort(newest('discoveredAt')):filtered;
        body = {posts: ordered.filter(visibleFeedPost)}; break;
      }
      case '/api/platforms': case '/fixtures/platforms.json': body = {platforms:[{id:'all',label:'Усі'},...platforms]}; break;
      case '/fixtures/regions.json': body = {regions,platforms,categories:[...new Set(posts.map(p=>p.category).filter(Boolean))].sort()}; break;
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
        const key=JSON.stringify([q.get('origin')||'',q.get('platform')==='all'?'':q.get('platform')||'',q.get('region')||'',q.get('category')==='all'?'':q.get('category')||'']);
        const prepared=!q.get('from')&&!q.get('to')&&!keyword && published?.summaries?.[key];
        if(prepared) {
          body=structuredClone(prepared);
          Object.assign(body,metricSummary(match));
          body.postsByDay=continuousDays(new Map(body.postsByDay.map(d=>[d.date,d.posts])));
          enrichSummary(body,match,analysis);
          body.aggregation={mode:'cloud',generatedAt:published.generated_at};
          break;
        }
        const days = new Map(), byPlatform = new Map(), byRegion = new Map();
        for (const p of match) {
          const date = publicationDay(p.publicationAt);
          if (/^\d{4}-\d{2}-\d{2}$/.test(date)) days.set(date, (days.get(date) || 0) + 1);
          byPlatform.set(p.platform, (byPlatform.get(p.platform) || 0) + 1);
          if (p.region) byRegion.set(p.region, (byRegion.get(p.region) || 0) + 1);
        }
        body = {totalPosts:match.length, uniqueSources:new Set(match.filter(p=>p.sourceId).map(p => p.platform+':'+p.sourceId)).size,
          ...metricSummary(match),
          sentiment:{positive:0,neutral:0,negative:0},
          undatedPosts:match.filter(p=>!publicationDay(p.publicationAt)).length,
          postsByDay:continuousDays(days,q.get('from'),q.get('to')),
          platformBreakdown:[...byPlatform].map(([platform,count])=>({platform,count})).sort((a,b)=>b.count-a.count||a.platform.localeCompare(b.platform)),
          regionBreakdown:[...byRegion].map(([region,count])=>({region,count}))};
        enrichSummary(body,match,analysis);
        body.aggregation={mode:'verified_archive',generatedAt:snapshot.updated_at||null};
        break;
      }
      default: return JSON.stringify({status:503,body:{error:'Цей розділ ще не підключений до хмарних даних.'}});
    }
    return JSON.stringify({status:200,body});
  }
}
