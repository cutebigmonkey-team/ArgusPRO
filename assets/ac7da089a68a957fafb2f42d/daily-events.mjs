// Extractive only. The caller supplies the current report window, excluding
// publications rejected by the relevance assessment. These are examples,
// never new archive entries, separate incident counts or sentiment scores.
// Some publishers provide a teaser in text and a full article in content.
// Keep both, without duplicating identical syndication fields or using UI labels.
export function articleFields(post,includeTitle=true){
  const preview=typeof post.text==='string'?post.text:'';
  const full=post.full_text;
  const original=typeof full==='string' && full.length>preview.length && full.startsWith(preview)
    && post.capture_mode!=='public_article_excerpt'?full:preview;
  // Preserve each source field separately. Never concatenate a headline
  // with a caption to invent a speaker, a handover or an attribution.
  const fields=[original,post.content,post.caption,post.description,post.transcript];
  if(includeTitle)fields.push(post.title);
  return [...new Set(fields.filter(v=>typeof v==='string' && v.trim()))];
}
export const credible=post=>post.source_match!=='search_query_only' && post.capture_mode!=='search_preview';
const service=/ДСНС|Державн\p{L}* служб\p{L}* України з надзвичайних ситуацій|рятувальни[кц]|пожежник|вогнебор/iu;
const exclude=/головн\p{L}* (?:новин|поді)|дайджест|підсумки (?:дня|тижня|доби)|топ[- ]?\d|ціни на пальне|графік цін|збір коштів|номер картки|рекламний матеріал|за добу.{0,40}виїзд|(?:у|в|на) (?:росії|рф|московщині|москві|території рф)(?!\p{L})/iu;
const disputed=/спростов|спростува|фейк|нібито|не відповідає дійсності|не підтверди|дезінформац|неправдива інформація/iu;
const nonUkrainian=/[ыэъё]|пожар|спасател|возгоран|чрезвычайн|пострадавш|эвакуац|погибш/iu;
const foreignService=/(?<!\p{L})(?:МЧС|ТАСС|РИА Новости|РІА Новини|МВД России|RT на русском)(?!\p{L})/iu;
const themes=[
  ['search',/пошуково-рятува|пошук\p{L}* (?:зникл|людей)|розбір завал|з-під завал|заверш\p{L}* пошук/iu],
  ['aid',/(?:переда(?:в|ли|ла|но)|отрима(?:в|ла|ли|но)|подарува(?:ли|в|ла)).{0,100}(?:авто|машин|пікап|технік|споряджен|допомог|обладнан|генератор)|допомог\p{L}* від партнер/iu],
  ['fire',/пожеж(?!ни[кц])|загорян|займанн|гасінн|загасил|полум’я/iu],
  ['rescue',/(?:в|у)рятува|порятун|евакуюва|евакуаці|деблокува|рятувальн\p{L}* роб|допомогли|ліквідува\p{L}* наслідки|надали допомогу|постраждал/iu],
  ['prevention',/клас\p{L}* безпеки|навчання|правила безпеки|профілактичн/iu],
  ['weather',/павод|негод|підтоплен|небезпечн\p{L}* (?:погодн|метеорологічн)|штормов\p{L}* попереджен/iu],
];
const captions={search:'Пошукові роботи',aid:'Допомога та оснащення',fire:'Пожежна безпека',rescue:'Рятувальні роботи',
  prevention:'Навчання та профілактика',weather:'Погодні загрози'};
const boilerplate=/^(?:детальніше|читайте|підпис|підпиш|джерело|фото|відео|сайт |надіслати новину|оновлено$|реклама)/iu;
const clean=s=>s.replace(/^[\s\p{Extended_Pictographic}\p{Emoji_Modifier}\uFE0F\u200D#!▪•]+/u,'')
  .replace(/#(?=\p{L})/gu,'').replace(/\s+/gu,' ').trim();
const pieces=value=>value.replace(/https?:\/\/\S+/gi,'').split(/\n+|(?<=[.!?])\s+(?=[«“\p{Lu}\d])/u)
  .map(clean).filter(s=>s.length>8 && /\p{L}/u.test(s) && !boilerplate.test(s) && !s.endsWith('?'));
const key=s=>s.toLowerCase().replace(/[^\p{L}\d]+/gu,' ').trim();
const clipped=(s,n)=>s.length<=n?s:s.slice(0,n-1).replace(/\s+\S*$/u,'').trimEnd()+'…';
const read=v=>typeof v==='string'?v.slice(0,1800):'';

function example(p){
  if(!p?.id || p.sample || !credible(p))return;
  const title=read(p.title), bodies=articleFields(p,false).map(read);
  const lead=[title,...bodies].join('\n').trim();
  if(!lead || (p.origin!=='dsns'&&!service.test(lead)) || !/[а-яіїєґ]{3}/iu.test(lead) ||
     exclude.test(lead) || disputed.test(lead) || nonUkrainian.test(lead) ||
     foreignService.test([p.source_name||p.sourceName,lead].join(' ')))return;
  const rows=[...new Set([title,...bodies].flatMap(pieces))];
  const topic=themes.find(([,match])=>match.test(lead));
  if(!topic)return;
  const [theme,match]=topic;
  const index=rows.findIndex(s=>match.test(s));
  if(index<0)return;
  // Never combine two sources, remove negations, infer a casualty total or
  // turn a headline into an assertion by stripping its qualification.
  const main=rows[index],heading=main.length<=104?main.replace(/\.$/u,''):captions[theme];
  const headline=key(main);
  const next=rows.slice(index+1).filter(s=>key(s)!==headline);
  let summary=main.length<=104&&next.length?next[0]:main;
  const second=next[summary===main?0:1];
  if(second && summary.length+second.length<230 && /[.!?]$/u.test(summary))summary+=' '+second;
  const titleText=summary===main?captions[theme]:heading;
  const words=new Set(key(main+' '+summary).split(' ').filter(w=>w.length>3 && w!=='дснс').map(w=>w.slice(0,6)));
  const places=new Set([...(main+' '+summary).matchAll(/(?:^|[\s,])(?:[ВвУу]|[Нн]а|[Бб]іля|[Пп]облизу)\s+([А-ЯІЇЄҐ][а-яіїєґ’ʼ'-]{2,})/gu)].map(m=>m[1]));
  const stamp=Date.parse(p.published_at||p.publishedAt)||0;
  const rank=(p.origin==='dsns'?3:0)+(/ДСНС/iu.test(lead)?2:0)+(places.size?1:0)+
    (next.length?1:0)+(/^https?:\/\//iu.test(p.url||'')?1:0)+(theme==='search'?2:0);
  return {id:p.id,theme,rank,stamp,places,words,headline,title:titleText,summary:clipped(summary,250)};
}

function overlap(a,b){
  let count=0;
  for(const word of a)if(b.has(word))count++;
  return count;
}
function sameStory(a,b){
  if(a.id===b.id)return true;
  if(a.places.size && b.places.size && !overlap(a.places,b.places))return false;
  if(a.headline===b.headline)return true;
  const common=overlap(a.words,b.words);
  return (common>=4 && common>=.67*Math.min(a.words.size,b.words.size)) ||
    (a.theme===b.theme && common>=3 && overlap(a.places,b.places)>0);
}

export function selectDailyEvents(posts){
  const candidates=posts.map(example).filter(Boolean).sort((a,b)=>b.rank-a.rank || b.stamp-a.stamp || String(a.id).localeCompare(String(b.id)));
  const chosen=[];
  // Give each subject a first slot, then allow independent events of the
  // same kind. Compare only with the five visible items, not every pair.
  for(const diverse of [true,false]){
    for(const c of candidates){
      if(chosen.length===5)break;
      if(diverse && chosen.some(row=>row.theme===c.theme))continue;
      if(!chosen.some(row=>sameStory(c,row)))chosen.push(c);
    }
  }
  return chosen.map(({id,title,summary})=>({id,title,summary}));
}
