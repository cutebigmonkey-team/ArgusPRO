// Translate the verified private snapshot into the existing Argus UI contract.
// No fixtures, remote images, or invented engagement/sentiment data.
import {assessment,enrichSummary} from './analysis.mjs';
export const safeUrl = value => {
  try { const u = new URL(value); return ['https:', 'http:'].includes(u.protocol) ? u.href : ''; }
  catch { return ''; }
};
const string = value => typeof value === 'string' ? value : '';
const count = value => Number.isSafeInteger(value) && value >= 0 ? value : 0;
export function toPost(item) {
  const url = safeUrl(item.url), sourceUrl = safeUrl(item.source_url);
  const name = string(item.source_name);
  const official = /(^|\.)dsns\.gov\.ua$/i.test(sourceUrl ? new URL(sourceUrl).hostname : url ? new URL(url).hostname : '') || /\bДСНС\b/u.test(name) || /(^|\s)ДСНС(\s|$|[.,])/u.test(name);
  let text = string(item.text);
  if (item.capture_mode === 'search_preview') text = 'Лише пошукове прев’ю. Повний текст не отримано.\n\n' + text;
  if (item.source_match === 'search_query_only') text = 'Авторство не підтверджено.\n\n' + text;
  return {
    id: item.id, platform: item.platform, origin: item.origin === 'dsns' || official ? 'dsns' : 'general',
    sourceId: string(item.source_id) || sourceUrl || name || item.platform,
    sourceName: name || item.platform, region: string(item.region),
    publishedAt: string(item.published_at) || string(item.observed_at),
    text, title: string(item.title), url, imageUrl: '', mentionTone: '',
    likes: count(item.likes), views: count(item.views), commentsCount: count(item.comments_count),
  };
}
export function createWorkspaceData(snapshot, analysis = null) {
  const posts = snapshot.items.filter(p => !p.sample).map(toPost).sort((a,b) => b.publishedAt.localeCompare(a.publishedAt));
  for (const p of posts) {
    if (analysis?.assessments?.[p.id]?.official_source === true) p.origin='dsns';
    const a = assessment(analysis,p.id);
    p.mentionTone = {positive:'praise',negative:'criticism',neutral:'other'}[a?.sentiment?.value] || '';
  }
  const platforms = [...new Set(posts.map(p => p.platform))].sort().map(id => ({id, label: id === 'rss' ? 'RSS' : id[0].toUpperCase() + id.slice(1)}));
  const regions = [...new Set(posts.map(p => p.region).filter(Boolean))].sort().map(name => ({name}));
  const sourceMap = new Map();
  for (const p of posts) {
    const key = p.platform + ':' + p.sourceId;
    if (!sourceMap.has(key)) sourceMap.set(key, {id:key, name:p.sourceName, platform:p.platform, region:p.region, origin:p.origin, status:'active', postCountTotal:0, postCount24h:0, lastPostAt:p.publishedAt, url:''});
    const s = sourceMap.get(key); s.postCountTotal++;
    if (Date.now() - Date.parse(p.publishedAt) <= 86400000 && Date.parse(p.publishedAt) <= Date.now()) s.postCount24h++;
  }
  return function response(path) {
    const u = new URL(path, 'https://argus.invalid'), q = u.searchParams;
    const match = posts.filter(p =>
      (q.get('origin') !== 'dsns' || p.origin === 'dsns') &&
      (!q.get('platform') || q.get('platform') === 'all' || p.platform === q.get('platform')) &&
      (!q.get('region') || p.region === q.get('region')) &&
      (!q.get('from') || Date.parse(p.publishedAt) >= Date.parse(q.get('from'))) &&
      (!q.get('to') || Date.parse(p.publishedAt) <= Date.parse(q.get('to'))));
    let body;
    switch (u.pathname) {
      // The main feed is all collected posts, including DSNS; its own tab filters DSNS.
      case '/api/posts': case '/fixtures/posts.json': body = {posts: match}; break;
      case '/api/platforms': case '/fixtures/platforms.json': body = {platforms:[{id:'all',label:'Усі'},...platforms]}; break;
      case '/fixtures/regions.json': body = {regions}; break;
      case '/api/sources': body = {sources:[...sourceMap.values()]}; break;
      case '/api/analytics/summary': {
        const days = new Map(), byPlatform = new Map(), byRegion = new Map();
        for (const p of match) {
          const date = p.publishedAt.slice(0,10);
          if (/^\d{4}-\d{2}-\d{2}$/.test(date)) days.set(date, (days.get(date) || 0) + 1);
          byPlatform.set(p.platform, (byPlatform.get(p.platform) || 0) + 1);
          if (p.region) byRegion.set(p.region, (byRegion.get(p.region) || 0) + 1);
        }
        body = {totalPosts:match.length, uniqueSources:new Set(match.map(p => p.platform+':'+p.sourceId)).size,
          totalViews:match.reduce((n,p)=>n+p.views,0), totalComments:match.reduce((n,p)=>n+p.commentsCount,0),
          totalInteractions:match.reduce((n,p)=>n+p.likes+p.commentsCount,0),
          sentiment:{positive:0,neutral:0,negative:0},
          postsByDay:[...days].sort().map(([date,posts])=>({date,posts})),
          platformBreakdown:[...byPlatform].map(([platform,count])=>({platform,count})),
          regionBreakdown:[...byRegion].map(([region,count])=>({region,count}))};
        enrichSummary(body,match,analysis);
        break;
      }
      default: return JSON.stringify({status:503,body:{error:'Цей розділ ще не підключений до хмарних даних.'}});
    }
    return JSON.stringify({status:200,body});
  };
}
