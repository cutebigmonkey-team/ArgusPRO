import {directMentionDetector,hasUnitMention} from './dsns-mentions.mjs';
import {publicationTopics} from './daily-topics.mjs';
import {dailyContent,leadershipOffice,compareSpeakers,speakerKey} from './daily-content.mjs';
import {articleFields,credible} from './daily-events.mjs';
import {assessment, enrichSummary, topicLabels} from './analysis.mjs';
import {summarizePostTone} from './post-tone.mjs';
import {publicationDay, publicationTime, undatedDiscoveryTime} from './analytics-date.mjs';
import {toPost,uniqueArchivePosts,observedReplies} from './workspace-data.mjs';

function startOfKyivDay(now) {
  const midnight=publicationDay(now.toISOString())+'T00:00:00';
  const zone=new Intl.DateTimeFormat('en',{timeZone:'Europe/Kyiv',timeZoneName:'longOffset'});
  const offset=zone.formatToParts(new Date(midnight+'Z')).find(p=>p.type==='timeZoneName').value.slice(3);
  return Date.parse(midnight+offset);
}

// Match a real registry identity only. Source names, article URLs and
// lookalike accounts on other platforms cannot establish newsroom ownership.
const newsroom = value => typeof value==='string' && /^(?:(?:(?:national|regional|local)_)?media|змі|медіа)$/iu.test(value.trim());
function registeredNotices(sources){
  const ids=new Map();
  for(const source of sources){
    if(source?.platform!=='telegram' || !source.id)continue;
    if(ids.has(source.id)){ids.set(source.id,null);continue;}
    ids.set(source.id,String(source.url||'').toLowerCase().replace(/\/$/,''));
  }
  return p=>{
    if(p.platform!=='telegram' || p.source_match==='search_query_only' || p.capture_mode==='search_preview')return '';
    const address=ids.get(p.source_id);
    if(!address || (p.source_url && String(p.source_url).toLowerCase().replace(/\/$/,'')!==address))return '';
    return address;
  };
}
// Legacy registry entries and reciprocal publisher links can be labeled
// public_information if the publisher has no structured newsroom metadata.
// Compare exact registered addresses, never display names or article links.
const outlets=new Map([
  ['telegram',new Set(['ukrinform_news','zhytomir_info','ivisti','glavcomua','rbc_ua_news','ternopoliany_te_ua',
    'suspilnenews','suspilnekherson','suspilnecherkasy','suspilneternopil','suspilnezhytomyr','suspilneodesa',
    'suspilnelviv','suspilnesumy','suspilnechernihiv','astrapress','mash','shot_shot'].map(key=>'https://t.me/'+key))],
  ['threads',new Set(['https://threads.com/@ukranewscom','https://threads.com/@lviv_media'])],
  ['max',new Set(['https://max.ru/mash','https://max.ru/shot'])],
  ['ok',new Set(['https://ok.ru/group/51773151707254'])],
  ['vk',new Set(['https://vk.com/club26284064','https://vk.com/tassagency','https://vk.com/rt_russian','https://vk.com/novostinamaile'])],
  ['rutube',new Set(['24141691','23460655','24309939','23484660'].map(id=>'https://rutube.ru/channel/'+id))],
  ['mailru',new Set(['https://news.mail.ru','https://news.mail.ru/rss','https://finance.mail.ru'])],
]);
const publisherDomains=new Set(['suspilne.media','ukrinform.ua','ukrinform.net','rbc.ua','glavcom.ua','zhitomir.info',
  'ternopoliany.te.ua','24tv.ua','babel.ua','detector.media','espreso.tv','hromadske.radio','hromadske.ua',
  'interfax.com.ua','kyivindependent.com','lb.ua','tsn.ua','tyzhden.ua','liga.net','pravda.com.ua','radiosvoboda.org',
  'slidstvo.info','unian.ua','zaxid.net','zn.ua','volynonline.com','gromada.group','bukvy.org',
  'aif.ru','banki.ru','gorod24.online','gtrkpskov.ru','interaffairs.ru','kommersant.ru','lenta.ru','meduza.io',
  'rambler.ru','rbc.ru','rg.ru','ria.ru','ru.themoscowtimes.com','tass.ru','currenttime.tv','dw.com']);
function publisherAddress(platform,value){
  if(typeof value!=='string' || !/^https?:\/\/\S+$/iu.test(value))return '';
  try{
    const url=new URL(value);
    if(url.username || url.password)return '';
    if(platform==='telegram'){
      const match=/^https:\/\/t\.me\/(?:s\/)?([a-z0-9_]{3,64})\/?$/iu.exec(value);
      return match?'https://t.me/'+match[1].toLowerCase():'';
    }
    if(platform==='threads'){
      const match=/^https:\/\/(?:www\.)?threads\.(?:net|com)\/(@[\w.]+)\/?$/iu.exec(value);
      return match?'https://threads.com/'+match[1].toLowerCase():'';
    }
    return url.href.replace(/\/$/,'');
  }catch{return '';}
}
function verifiedChannel(source,refs){
  // The collector checks that the channel links back to the same publisher
  // before recording discovered_public_channel. A plain link is insufficient.
  if(source?.platform!=='telegram' || !String(source.id).startsWith('discovery-'))return false;
  return refs.some(ref=>{
    if(ref?.kind!=='discovered_public_channel' || !Number.isFinite(Date.parse(ref.verified_at)))return false;
    try{
      const url=new URL(ref.url);
      return url.protocol==='https:' && !url.username && !url.password && !url.port &&
        publisherDomains.has(url.hostname.replace(/^www\./,''));
    }catch{return false;}
  });
}
function mediaLookup(sources){
  const byId=new Map(), byUrl=new Map();
  const add=(index,key,source)=>index.set(key,index.has(key)?null:source);
  for(const source of sources){
    if(!source?.platform)continue;
    // Hostless migrates just this original portal entry to the publisher's
    // RSS endpoint, leaving the previous URL in the operator's Drive catalog.
    const migrated=source.platform==='mailru' && source.id==='sheet-2ee07aff1d7a6cb7fecbde0e' &&
      ['https://mail.ru','https://mail.ru/'].includes(source.url);
    const prefix=source.platform+':',address=migrated?'https://news.mail.ru/rss':publisherAddress(source.platform,source.url);
    const entry={source,address};
    if(source.id)add(byId,prefix+source.id,entry);
    if(address)add(byUrl,prefix+address,entry);
  }
  return post=>{
    if(!credible(post) || post.origin==='dsns')return false;
    const prefix=post.platform+':',address=publisherAddress(post.platform,post.source_url);
    const linked=address?byUrl.get(prefix+address):undefined;
    const entry=post.source_id?byId.get(prefix+post.source_id):linked;
    if(entry===null || linked===null || (linked && entry!==linked) ||
        (entry?.address && byUrl.get(prefix+entry.address)===null))return false;
    const source=entry?.source;
    if(source?.origin==='dsns' || (source?.url && !entry.address) || (post.source_url && !address) ||
       (source?.url && address && entry.address!==address))return false;
    const refs=Array.isArray(source?.references)?source.references:[];
    const owners=refs.filter(ref=>ref?.kind==='verified_public_profile' && ref.owner_kind);
    if(owners.some(ref=>ref.owner_kind!=='media'))return false;
    const category=String(source?.category||post.category||'').trim().toLowerCase();
    if(/^(?:government|dsns|agency|public_official|politician|law_enforcement|civil_society|blogger|commentary|war_correspondent|military_blog)$/u.test(category))return false;
    const identified=owners.length>0 || newsroom(category) || (category==='public_information' && newsroom(post.category));
    if(['rss','website','web','news'].includes(post.platform)){
      // Preserve the legacy feed contract for rows without a registry field.
      // A modern RSS endpoint may equally belong to an agency or a private blog.
      const site=entry?.address||address;
      if(!site)return identified || (!post.source_id && !category && post.platform==='rss');
      const url=new URL(site);
      if(/(?:^|\.)(?:gov(?:\.ua|\.ru)?|fsb\.ru|mil\.ru|mid\.ru|kprf\.ru|ldpr\.ru|aviales\.ru)$/iu.test(url.hostname))return false;
      return identified || (!url.port && publisherDomains.has(url.hostname.replace(/^www\./,'')));
    }
    if(post.platform==='mailru')return outlets.get('mailru').has(entry?.address);
    if(identified)return true;
    if(category && category!=='public_information')return false;
    return Boolean(entry?.address && (outlets.get(post.platform)?.has(entry.address) || verifiedChannel(source,refs)));
  };
}

// Require an explicit role, full name and speech verb or direct quotation in one field.
// Keep regional offices distinct so they cannot fill national leadership slots.
const service=String.raw`(?:ДСНС|Державної служби(?: України)? з надзвичайних ситуацій)`;
const division=String.raw`(?:ГУ|Головного управління|обласного управління)`;
const region=String.raw`(?:[ув] (?:(?:м\. ?|місті )?Києві|[а-яіїєґ-]{3,32} (?:області|обл\.))|[а-яіїєґ-]{3,32}(?:щини|ччини)|Волині|Закарпаття|Буковини|Києва|області)`;
const regional=String.raw`(?:(?:начальник|начальниця) ${division}|(?:речник|речниця)(?: пресслужби)?(?: ${division})?) ${service}(?: України)? ${region}`;
const pressOffice=String.raw`(?:речник|речниця)(?: пресслужби)?(?: ${division})? ${service}`;
const police=String.raw`(?:голова|(?:т\. ?)?в\. ?о\. голови) (?:НПУ|Нацполіції|Національної поліції)`;
// A free-form city here would consume the first name in “міський голова Іван Коваль”.
const city=String.raw`(?:Вінниці|Дніпра|Донецька|Житомира|Запоріжжя|Івано-Франківська|Києва|Ковеля|Кропивницького|Луганська|Луцька|Львова|Миколаєва|Одеси|Полтави|Рівного|Сум|Тернополя|Ужгорода|Харкова|Херсона|Хмельницького|Черкас|Чернівців|Чернігова|Чорткова)`;
const mayor=String.raw`(?:(?:[а-яіїєґ-]{1,36}ський )?міськ(?:ий|а) голова(?: ${city})?|мер [а-яіїєґ'’ʼ-]{3,32})`;
const ombudsman=String.raw`(?:омбудсмен(?:ка)?|уповноважен(?:ий|а) (?:Верховної Ради України|ВРУ?) з прав людини)`;
const ombudsmanRole=new RegExp('^'+ombudsman+'$','iu');
const office=String.raw`(?<role>${ombudsman}|${regional}|${pressOffice}|${mayor}|голова ДМС України|${police}|командувач НГУ|т\.в\.о\. голови ДПСУ|${leadershipOffice})(?: України)?`;
const person=String.raw`(?<name>[А-ЯІЇЄҐ][а-яіїєґ’ʼ'-]{1,40} [А-ЯІЇЄҐ][а-яіїєґ’ʼ'-]{1,40})`;
const properName=/^[А-ЯІЇЄҐ][а-яіїєґ’ʼ'-]+ [А-ЯІЇЄҐ][а-яіїєґ’ʼ'-]+$/u;
const attribution=String.raw`(?:повідомив|повідомила|зазначив|зазначила|розповів|розповіла|наголосив|наголосила|пояснив|пояснила|заявив|заявила|підкреслив|підкреслила|уточнив|уточнила|прокоментував|прокоментувала|додав|додала|зауважив|зауважила|написав|написала|поінформував|поінформувала|подякував|подякувала|відзначив|відзначила|закликав|закликала|сказав|сказала|озвучив|озвучила|доповів|доповіла|каже|зазначає|пояснює|повідомляє|розповідає)`;
// The only intervening words may identify the interview or its outlet.
// Never search forward to a later, possibly unrelated, verb or name.
const outlet=String.raw`(?:Суспільному(?: (?:Вінниця|Дніпро|Донбас|Житомир|Запоріжжя|Івано-Франківськ|Київ|Кропивницький|Луцьк|Львів|Миколаїв|Одеса|Полтава|Рівне|Суми|Тернопіль|Ужгород|Харків|Херсон|Хмельницький|Черкаси|Чернівці|Чернігів))?|Житомир\.info|Укрінформу|РБК-Україна|[«“][^»”!?]{1,55}[»”])`;
const interview=String.raw`(?:[ву] (?:прямому )?(?:теле)?ефірі(?: (?:телемарафону|${outlet}))?|[ув] коментарі(?: (?:виданню|редакції))?(?: ${outlet})?|на брифінгу|журналістам|${outlet})`;
const excludedSpeaker=new RegExp(String.raw`(?:^|[^\p{L}])(?:не (?:${attribution} )?|колишній |колишня |екс(?: |\p{Pd} ?)|в\. ?о\. )$`,'iu');
const boundary=String.raw`(?<![\p{L}\p{Pd}])`;
const spoken=String.raw`(?:${interview} )?${attribution}(?=[ ,:;.!?]|$)`;
const statedBy=String.raw`${attribution} (?:${interview} )?`;
const statements=[
  new RegExp(String.raw`${boundary}${office} ${person} ?: ?(?<quote>«[^«»]{1,1200}»|“[^“”]{1,1200}”|"[^"]{1,1200}")`,'giu'),
  new RegExp(String.raw`${boundary}${office} ${person} ${spoken}`,'giu'),
  new RegExp(String.raw`${boundary}${statedBy}${office} ${person}(?=[ ,:;.!?]|$)`,'giu'),
  new RegExp(String.raw`${boundary}${person}, ${office}, ${spoken}`,'giu'),
  new RegExp(String.raw`${boundary}${statedBy}${person}, ${office}(?=[,;.!?]|$)`,'giu'),
];
// A quoted public statement is evidence of what was said. Never
// translate negotiations or an announcement into a completed evacuation.
const evacuation=/(?:евакуаці\p{L}*|евакуюва\p{L}*) (?:\p{L}+ ){0,3}(?:цивільн|людей|дітей|населення|мешканців|жителів|родин|сімей|громадян)/iu;
const ombudsmanText=/омбудсмен|уповноважен(?:ий|а) (?:Верховної Ради України|ВРУ?) з прав людини/iu;
function attributedSpeakers(post,onStatement){
  const found=new Map();
  for(const part of articleFields(post)){
    if(!/ДСНС|надзвичайних\s+ситуацій|рятувальник|вогнебор|МВС|внутрішніх\s+справ|НПУ|Нацполіції|Національної\s+поліції|НГУ|ДПСУ|ДМС/iu.test(part) && !ombudsmanText.test(part))continue;
    const body=part.replace(/\s+/gu,' ');
    for(const pattern of statements)for(const match of body.matchAll(pattern)){
      const {name,quote}=match.groups;
      if(quote && !/\p{L}/u.test(quote))continue;
      if(ombudsmanRole.test(match.groups.role) &&
          !passages({text:part}).some(line=>line.includes(match[0]) && evacuation.test(line) && !disputedNotice.test(line)))continue;
      if(/міськ[аи]й? голова|мер /iu.test(match.groups.role) && !/ДСНС|рятувальник|вогнебор/iu.test(body))continue;
      const role=match.groups.role.replace(/(?:Нацполіції|Національної поліції)$/iu,'НПУ').replace(/\. (?=[во]\.)/giu,'.');
      // A third name-like word may mean an unrecognized locality before
      // the full name. Do not report the locality and first name as a person.
      const end=match.index+match[0].length;
      if(match[0].endsWith(name) && /^ [А-ЯІЇЄҐ][а-яіїєґ]/u.test(body.slice(end,end+3)))continue;
      const before=body.slice(Math.max(0,match.index-32),match.index);
      if(!properName.test(name) || name.startsWith('України ') || excludedSpeaker.test(before))continue;
      const key=(role+' '+name).toLocaleLowerCase('uk')
        .replace('головного управління дснс','гу дснс').replace(/дснс(?: україни)? [ув] /u,'дснс у ');
      found.set(key,{role,name});
      onStatement?.(role,name,match,part);
    }
  }
  return found;
}

const otherStatement=new RegExp('(?<!\\p{L})'+attribution+'(?!\\p{L})|: ?[«“"]','iu');
const speechBoundary=/(?<=[.!?…][»”"]?)\s+|[;\n]+/u;
// Revisit only the selected source links. The matching field and the
// validated role/name span matter even when a teaser lists all speakers.
export function speakerStatement(post,person){
  if(!credible(post) || !person?.name || !person.role)return;
  const wanted=speakerKey(person.name,person.role);
  let selected;
  const people=attributedSpeakers(post,(role,name,match,part)=>{
    if(selected || speakerKey(name,role)!==wanted)return;
    // Keep the same offsets as the single-space matcher, while retaining
    // paragraph boundaries outside the match (including abbreviations).
    const source=part.replace(/\s+/gu,s=>/[\r\n]/u.test(s)?'\n':' ');
    const lead=source.slice(0,match.index),tail=source.slice(match.index+match[0].length);
    const direct=match.groups.quote || tail.match(/^: ?(«[^«»]+»|“[^“”]+”|"[^"]+")/u)?.[1];
    const before=lead.split(speechBoundary).at(-1),after=tail.split(speechBoundary,1)[0];
    // An indirect statement is a report by the publisher, not a direct
    // quotation. Reject a shared clause instead of guessing who said what.
    if(!direct && (otherStatement.test(before) || otherStatement.test(after)))return;
    const comment=direct || (before+match[0]+after).trim();
    if(comment.length>340 || !/\p{L}/u.test(comment))return;
    selected={comment};
    if(direct && lead.trim() && !lead.includes(name) && !otherStatement.test(lead))
      selected.context=lead;
  });
  if(selected && people.size>1)delete selected.context;
  return selected;
}

// The optional discussion counter describes a post, not an individual
// comment. Keep only the latest in-window reading beside its reply IDs.
const discussionCounts=new WeakMap();
export async function readReportComments(drive, items, now, signal, evidence, period='7d') {
  const end=now.getTime(), start=end-(period==='24h'?1:7)*86400000;
  const parents=new Map();
  uniqueArchivePosts(items,(key,post)=>{
    const at=publicationTime(post.published_at || post.publishedAt);
    if(Number.isFinite(at) && at>=start && at<=end)parents.set(key,post);
  });
  if(!parents.size)return true;
  signal.throwIfAborted();
  const catalog=await drive.readCommentsCatalog();
  signal.throwIfAborted();
  if(!catalog)return false;
  const seenPages=new Set();
  const pages=catalog.pages.filter(page=>{
    if(seenPages.has(page.sha256) || publicationTime(page.last)<start || publicationTime(page.first)>end)return false;
    if(!page.platforms.some(platform=>page.posts.some(id=>parents.has(platform+':'+id))))return false;
    seenPages.add(page.sha256);
    return true;
  }).sort((a,b)=>publicationTime(b.last)-publicationTime(a.last));
  function keep(rows){
    for(const row of rows){
      if(!row || row.sample || typeof row.id!=='string' || !row.id.trim())continue;
      const post=parents.get(row.platform+':'+row.post_id);
      if(!post || row.platform!==post.platform)continue;
      const parentAt=publicationTime(post.published_at || post.publishedAt);
      const published=publicationTime(row.published_at);
      // An undated comment observed in this window on an in-window parent
      // already existed by the cutoff; retain that observation as a floor.
      const at=Number.isFinite(published)?published:publicationTime(row.collected_at);
      if(!Number.isFinite(at) || at<parentAt || at>end)continue;
      if(!evidence.has(post.id))evidence.set(post.id,new Map());
      const entries=evidence.get(post.id);
      // Hostless hashes the old post ID into row.id. After a parent alias
      // changes, use the stable platform reply ID within this one parent.
      const id=(typeof row.external_id==='string' && row.external_id.trim()) || row.id;
      entries.set(id,Math.min(at,entries.get(id)??Infinity));
      const count=row.post_comments_count;
      if(row.platform!=='telegram' || !Number.isSafeInteger(count) || count<0)continue;
      const checked=publicationTime(row.post_comments_checked_at??row.collected_at);
      const prior=discussionCounts.get(entries);
      if(checked>=at && checked<=end && (!prior || checked>prior.checked ||
          (checked===prior.checked && count>prior.count)))discussionCounts.set(entries,{checked,count});
    }
  }
  // Independent immutable pages need not queue behind the slowest read.
  // Keep completed counts on timeout without launching the full catalog.
  let cursor=0,complete=true,denied=false;
  async function worker(){
    while(!denied && cursor<pages.length){
      signal.throwIfAborted();
      const page=pages[cursor++];
      let rows;
      try{rows=await drive.readCommentsPage(page);}
      catch(error){
        if([401,403].includes(error.status)){denied=true;throw error;}
        signal.throwIfAborted();
        complete=false;
        continue;
      }
      signal.throwIfAborted();
      if(!denied)keep(rows);
    }
  }
  await Promise.all(Array.from({length:Math.min(4,pages.length)},worker));
  return complete;
}

// Keep titles, sentences and source fields separate. A partner mentioned in
// one paragraph cannot turn an unrelated receipt in another into a delivery.
function passages(post){
  return articleFields(post)
    .flatMap(value=>value.split(/(?<=[.!?])\s+|[;\n]+/u)).map(line=>line.trim()).filter(Boolean);
}
const disputedNotice=/фейк про евакуац|спростувал|не повідомля|не підтверди|нібито|неправдива інформація|[?]/iu;
const informationSubject=/дезінформац|маніпуляц|пропаганд|мереж\p{L}* (?:псевдомедіа|сайтів)|(?:фейков|підроблен)\p{L}* (?:повідомлен|сайт|акаунт|документ|лист|сторінк)|поширю\p{L}* фейк/iu;
export function noticeQuote(post,key){
  if(!credible(post))return;
  if(key==='informationNotices')return passages(post).find(line=>informationSubject.test(line) &&
    !line.includes('?') && /вияв|викри|зафікс|попередж|поширю|поширил|спрост|іміту|маску|створи|діє мережа/iu.test(line));
  if(key!=='civilNotices')return;
  return passages(post).find(line=>{
    if(!evacuation.test(line) || disputedNotice.test(line))return false;
    if(post.origin==='dsns' && /повідомля|організува|евакуюва|проводя|трива|здійсню|заверш|оголос|розпоча|допомог/iu.test(line))return true;
    return ombudsmanText.test(line) && [...attributedSpeakers({text:line}).values()].some(p=>ombudsmanRole.test(p.role));
  });
}
const unconfirmed=/(?:^|[^\p{L}])(?:не|нібито|якби|якщо|щоб|аби|можливо|начебто|буцімто|би|б|буде|будуть|(?:плану|заплан|обіця|очіку)\p{L}*|спрост[\p{L}]*|фейк[\p{L}]*|not|never|would|will|may|might)(?!\p{L})|\?/iu;
const completedTransfer=/(?<!\p{L})(?:(?:переда|отрима|одержа|подарува)(?:в|ла|ли|ло|но)|вручи(?:в|ла|ли|ло)|вручено|надійш(?:ов|ла|ли|ло)|donated|handed over)(?!\p{L})/iu;
const aidContext=/гуманітарн|благодійн|партнер|донор|волонтер|фонд(?:у)?\s+[«“„"]|humanitarian|donated/iu;
const donor=String.raw`(?<donor>(?:(?:міжнародні|міжнародних|[а-яіїєґ’ʼ'-]{2,30}(?:ськ|цьк|зьк)(?:і|их))\s+)?(?:партнер(?:и|ів)|волонтер(?:и|ів)|донор(?:и|ів))(?:\s+(?:із|з|зі)\s+[\p{L}’'-]+)?|(?:благодійн(?:ий|ого)\s+)?фонд(?:у)?(?:\s+(?:«[^»]{1,80}»|“[^”]{1,80}”|„[^“]{1,80}“|"[^"]{1,80}"))?)`;
const recipient=String.raw`(?<recipient>ДСНС(?: України)?|рятувальникам|вогнеборцям|пожежникам)`;
// In subject position the receipt verb delimits the locality. Do not
// extend the indirect object of a transfer, where it could be the item.
const receiver=String.raw`(?<recipient>ДСНС(?: України)?|(?:рятувальники|вогнеборці|пожежники)(?:\s+(?<place>[а-яіїєґ][а-яіїєґ’ʼ'-]{1,39}(?:\s+області)?))?)`;
const delivered=String.raw`(?<delivered>[^,;:.!?]{1,140})`;
// In aid notices the dash can separate a named charity from the actual
// item. Keep ordinal counts and place names verbatim, without inferring totals.
const charity=String.raw`(?<donor>(?:[а-яіїєґ’ʼ'-]{2,30}(?:ськ|цьк|зьк)ої\s+)?благодійної\s+організації\s+(?:«[^»]{1,80}»|"[^"]{1,80}"|[a-z][a-z'-]*(?:\s+[a-z][a-z'-]*){0,5}))`;
// A named organisation can also be the subject. Keep the place only when
// a following equipment noun separates it unambiguously from the donation.
const charitySubject=String.raw`(?<donor>(?:[а-яіїєґ’ʼ'-]{2,30}(?:ськ|цьк|зьк)а\s+)?благодійна\s+організація\s+(?:«[^»]{1,80}»|"[^"]{1,80}"|[a-z][a-z'-]*(?:\s+[a-z][a-z'-]*){0,5}))`;
const localRecipient=String.raw`(?<recipient>(?:рятувальникам|вогнеборцям|пожежникам)(?:\s+(?<place>[а-яіїєґ’ʼ'-]{2,45}(?:\s+області)?))?)`;
const equipment=String.raw`(?<delivered>(?:(?:один|два|три|черговий|новий|нові|пожежний|пожежні|спеціалізований|броньований|евакуаційний|[1-9]\d?)\s+){0,4}(?:автомобіл[ьі]|генератор(?:и)?|пікап(?:и)?|авто)(?!\p{L})[^,;:.!?]{0,95})`;
// An internal civil protection programme is not evidence of a foreign donor.
const communityVehicle=/^(?:у|в) (?:межах|рамках) (?:реалізації )?про[єе]кту (?:МВС )?«Офіцер-рятувальник громади»(?:, започаткованого Міністерством внутрішніх справ України)?,? (?<recipient>офіцерам-рятувальникам (?:[а-яіїєґ’ʼ'-]+ )?громад(?: [а-яіїєґ’ʼ'-]+)?) (?:було )?переда(?:ли|но) (?<delivered>(?:[1-9]\d?|два|три|чотири|п[’ʼ']ять|шість|сім|вісім|дев[’ʼ']ять|десять) (?:нових |нові )?(?:спеціалізованих |спеціалізовані )?(?:пікапів|пікапи|автомобіл(?:і|ів) на базі пікапів))$/iu;
const deliveries=[
  new RegExp(String.raw`^${charitySubject}\s+(?:передала|подарувала)\s+${localRecipient}\s+${equipment}$`,'iu'),
  new RegExp(String.raw`^${receiver}\s+отрима(?:в|ла|ли|ло)\s+(?:чергову\s+|гуманітарну\s+)?допомогу\s+від\s+${charity}\s+[–—-]\s+${delivered}$`,'iu'),
  new RegExp(String.raw`^${receiver}\s+отрима(?:в|ла|ли|ло)\s+${delivered}\s+від\s+${charity}$`,'iu'),
  new RegExp(String.raw`^${donor}\s+(?:переда|подарува)(?:в|ла|ли|ло)\s+${recipient}\s+${delivered}$`,'iu'),
  new RegExp(String.raw`^${receiver}\s+отрима(?:в|ла|ли|ло)\s+від\s+${donor}\s+${delivered}$`,'iu'),
  new RegExp(String.raw`^${receiver}\s+отрима(?:в|ла|ли|ло)\s+${delivered}\s+від\s+${donor}$`,'iu'),
];
// A local service can announce the receipt without naming a donor. Require
// both the receiving crew and identifiable supplies in the same statement.
const brigade=/пожежн(?:а|ій|ої|о-рятувальн(?:а|ій|ої))\s+(?:команд|частин)/iu;
const localPrefix=String.raw`(?:(?:[а-яіїєґ’ʼ'-]{2,32}(?:ськ|цьк|зьк)|місцев|добровільн)(?:і|им|их|а|ій|ої)\s+)?`;
const localSuffix=String.raw`(?:\s+(?:[увз]|із|зі|на)\s+|\s+)(?<place>[а-яіїєґ’ʼ'-]{2,45}(?:\s+(?:області|району|районі|громади|громаді))?)`;
const aidRecipient=role=>String.raw`(?<recipient>${localPrefix}(?:${role}|(?:ГУ\s+)?ДСНС(?: України)?)(?:${localSuffix})??)`;
const receiving=aidRecipient(String.raw`рятувальники|надзвичайники|вогнеборці|пожежники|(?:підрозділ(?:и)?|головне управління|фахівці|бійці) ДСНС(?: України)?|(?:державна )?пожежн(?:а|о-рятувальна) (?:команда|частина)`);
const receivingTo=aidRecipient(String.raw`рятувальникам|надзвичайникам|вогнеборцям|пожежникам|(?:підрозділ(?:ам|у)|головному управлінню|фахівцям|бійцям) ДСНС(?: України)?|(?:державній )?пожежн(?:ій|о-рятувальній) (?:команді|частині)`);
const receivingFor=aidRecipient(String.raw`рятувальників|надзвичайників|вогнеборців|пожежників|(?:підрозділ(?:ів|у)|головного управління|фахівців|бійців) ДСНС(?: України)?|(?:державної )?пожежн(?:ої|о-рятувальної) (?:команди|частини)`);
const handoff=String.raw`(?:було\s+)?(?:(?:переда|подарува)(?:ли|но)|вручили|вручено)`;
const itemQualifier=/(?:[1-9]\d{0,4}|один|одну|одна|дв[аі]|три|чотири|п[’ʼ']ять|шість|сім|вісім|дев[’ʼ']ять|десять|партію|комплект(?:и|ів)?|(?:нов|сучасн|спеціалізован|спеціальн|захисн|пожежн|(?:пожежно-|аварійно-)?рятувальн|дихальн|гідравлічн|евакуаційн|дизельн|потужн|надувн|моторн|тепловізійн)(?:ий|ого|у|е|і|их|а|ої))/u;
const itemName=/(?:автомобіл(?:ь|і|ів|я)|авто|автоцистерн[ауи]?|автодрабин[ауи]?|машин[ауи]?|пікап(?:и|ів)?|(?:електро)?генератор(?:и|ів)?|мотопомп[ауи]?|вогнегасник(?:и|ів)?|рукав(?:и|ів)|тепловізор(?:и|ів)?|каск[аиу]?|шолом(?:и|ів)?|костюм(?:и|ів)?|апарат(?:и|ів)?|(?:спец)?одяг(?:у)?|спорядження|обладнання|(?:спец)?технік[ау]|(?:спец)?інструмент(?:и|ів|у)?|чов(?:ен|ни|нів)|засоб(?:и|ів) (?:індивідуального )?захисту)/u;
const supplies=String.raw`(?<delivered>(?:${itemQualifier.source}\s+){0,5}${itemName.source}(?!\p{L})[^,;:.!?]{0,95})`;
const council=String.raw`(?<donor>${localPrefix}(?:громада|(?:міська|селищна|обласна|сільська) рада|благодійники|уряд \p{L}{3,32}|посольство \p{L}{3,32}|обласна адміністрація|волонтери|партнери))`;
const activeTransfer=String.raw`(?:переда|подарува|вручи)(?:в|ла|ли|ло)`;
const arrival='надійш(?:ов|ла|ли|ло)';
const vehicleKeys=String.raw`(?<delivered>ключі від (?:(?:[1-9]\d{0,2}|двох|трьох|чотирьох|п[’ʼ']яти|нових|нового|нової|пожежних|пожежно-рятувальних|спеціалізованих|спеціалізованого)\s+){0,4}(?:автомобіл(?:я|ів)|авто|пікапів|автоцистерн(?:и)?))`;
const localTransfers=[
  new RegExp(String.raw`^${receivingTo}\s+${handoff}\s+${vehicleKeys}$`,'iu'),
  new RegExp(String.raw`^${receiving}\s+(?:отрима|одержа)(?:ли|ла|в|ло)\s+${vehicleKeys}$`,'iu'),
  new RegExp(String.raw`^${receiving}\s+(?:отрима|одержа)(?:ли|ла|в|ло)\s+${supplies}$`,'iu'),
  new RegExp(String.raw`^${receivingTo}\s+${handoff}\s+${supplies}$`,'iu'),
  new RegExp(String.raw`^для\s+${receivingFor}\s+${handoff}\s+${supplies}$`,'iu'),
  new RegExp(String.raw`^${supplies}\s+${handoff}\s+${receivingTo}$`,'iu'),
  new RegExp(String.raw`^${handoff}\s+${supplies}\s+для\s+${receivingFor}$`,'iu'),
  new RegExp(String.raw`^${handoff}\s+${receivingTo}\s+${supplies}$`,'iu'),
  new RegExp(String.raw`^${council}\s+${activeTransfer}\s+${receivingTo}\s+${supplies}$`,'iu'),
  new RegExp(String.raw`^${council}\s+${activeTransfer}\s+${supplies}\s+${receivingTo}$`,'iu'),
  new RegExp(String.raw`^${council}\s+${activeTransfer}\s+${supplies}\s+для\s+(?:потреб\s+)?${receivingFor}$`,'iu'),
  new RegExp(String.raw`^${receivingTo}\s+${council}\s+${activeTransfer}\s+${supplies}$`,'iu'),
  new RegExp(String.raw`^до\s+${receivingFor}\s+${arrival}\s+${supplies}$`,'iu'),
  new RegExp(String.raw`^${supplies}\s+${arrival}\s+до\s+${receivingFor}$`,'iu'),
];
const namedProvider=new RegExp(String.raw`^(.+?)\s+від\s+(?:${donor}|(?<institution>(?:уряду|посольства) \p{L}{3,32}|(?:міської|селищної|обласної|сільської) ради))$`,'iu');
const locality=/^[А-ЯІЇЄҐ][а-яіїєґ’ʼ'-]+(?:-[А-ЯІЇЄҐ][а-яіїєґ’ʼ'-]+)*(?:\s+(?:області|району|районі|громади|громаді))?$/u;
function localTransfer(sentence,quote){
  const line=sentence.replace(/^(?:[УуВв]|[Нн]а)\s+[А-ЯІЇЄҐ][а-яіїєґ’ʼ'-]+(?:\s+області)?,?\s+/u,'');
  for(const pattern of localTransfers){
    const match=pattern.exec(line);
    if(!match)continue;
    const {recipient,place,delivered}=match.groups;
    if(place && !locality.test(place) && !/^(?:області|району|громади)$/iu.test(place))continue;
    const provider=namedProvider.exec(delivered);
    if(provider && !match.groups.donor)return {quote,recipient,delivered:provider[1],donor:provider.groups.donor||provider.groups.institution};
    if(/\sвід\s/iu.test(delivered)&&!/^ключі від /iu.test(delivered))continue;
    return match.groups.donor?{quote,recipient,delivered,donor:match.groups.donor}:{quote,recipient,delivered};
  }
}
// A relief shipment distributed by rescuers is not aid to those rescuers.
const otherDestination=/(?<!\p{L})(?:школі|лікарні|дитсадку|університету|притулку|мешканцям|жителям|цивільним|постраждалим|людям|переселенцям|дітям|населенню|(?:для|на потреби)\s+(?:(?:забезпечення|потреб|місцевих|місцевого|постраждалих|цивільного|мирних)\s+){0,2}(?:мешканців|жителів|цивільних|постраждалих|переселенців|населення|лікарні|школи|дітей|родин|людей))(?!\p{L})/iu;
const rescueReceipt=/(?:рятувальники|вогнеборці|пожежники|ДСНС)(?:\s+[\p{L}’ʼ'-]+){0,3}\s+отрима(?:ли|ла|в|ло)(?!\p{L})|(?:переда|подарува)(?:ли|ла|в|ло|но)\s+(?:ДСНС|рятувальникам|вогнеборцям|пожежникам)(?!\p{L})|(?:рятувальникам|вогнеборцям|пожежникам)(?:\s+[\p{L}’ʼ'-]+){0,3}\s+(?:переда|подарува)(?:ли|ла|в|ло|но)(?!\p{L})|(?:donated|handed over).{1,100} to (?:the )?firefighters/iu;
const procurement=/закуп|придба|тендер|за власні кошти|збір (?:коштів|на )|збирають кошти/iu;
const promotion=/(?<!\p{L})(?:реклама|рекламн(?:ий матеріал|а публікація|их правах)|на правах реклами|купуйте|замовляйте|промокод|знижка|акційна ціна)(?!\p{L})/iu;
const disputedRescue=/спростувал|спростовує|фейк|неправд|це не так(?!\p{L})|не відповідає дійсності|не підтверд|непідтверджен|підтвердження немає|передач[ауі] (?:скасова|відклада|відклали|не відбул)|лише у планах/iu;
export function partnerDelivery(post,classified=false){
  if(!credible(post) || post.sample)return null;
  const lines=passages(post);
  if(lines.some(line=>disputedRescue.test(line)||promotion.test(line)))return null;
  const labelled=lines.some(line=>/^(?:донор|партнер)\s*:\s*\S/iu.test(line));
  // A label alone must not override a denial or a promise in the prose.
  const disputed=lines.some(line=>otherDestination.test(line)||procurement.test(line) || /(?:переда|отрима|одерж|вруч|надій|отримув|подару|дарува|donat|handed over)/iu.test(line)
    && (unconfirmed.test(line) || /передадуть|передасть|отрима[єю]|подару[єю]|передати|подарувати|отримати|вручити|одержати|надійде/iu.test(line)));
  const disputedHeadlines=disputed?new Set(passages({title:post.title})):null;
  let fallback=null;
  for(const [i,quote] of lines.entries()){
    const next=lines[i+1]||'';
    if(/^(?:його|її|їх|це обладнання|цю допомогу|отриман\p{L}* (?:обладнання|допомогу|техніку))\s+/iu.test(next) &&
      /переда|відда|розда|достав|призначен/iu.test(next) && otherDestination.test(next))continue;
    if(!completedTransfer.test(quote) || unconfirmed.test(quote) || disputedHeadlines?.has(quote)
      || otherDestination.test(quote) || procurement.test(quote) || /…|\.{3}/iu.test(quote)
      || /(?:новин|повідомлення|запит|вітання|інформаці|слово|сигнал|пропозиці|обіцянк|запрошення|лист(?:а|и)?(?:\s|[.!]|$)|штраф|нагород|відзнак|подяк)/iu.test(quote))continue;
    const sentence=quote.replace(/^[\p{Extended_Pictographic}\uFE0F\u200D\s•▪#]+/u,'')
      .replace(/^(?:сьогодні|вчора|учора)[, ]+/iu,'')
      .replace(/^\d{1,2} (?:січня|лютого|березня|квітня|травня|червня|липня|серпня|вересня|жовтня|листопада|грудня)[, ]+/iu,'').replace(/[.!]+$/u,'');
    const programme=communityVehicle.exec(sentence);
    if(programme && !disputed)return {quote,...programme.groups};
    const local=localTransfer(sentence,quote);
    if(local)return local;
    if(/^(?:що\s+)?передано\s*:/iu.test(quote)){
      if(disputed || !labelled || !lines.some(line=>/^(?:отримувач|одержувач)\s*:\s*(?:ДСНС|рятувальники|вогнеборці|пожежники)/iu.test(line)))continue;
    }else if(!classified && !aidContext.test(quote))continue;
    for(const pattern of deliveries){
      const match=pattern.exec(sentence);
      if(!match)continue;
      // A region following "рятувальникам" can qualify the recipient.
      // Keep the sentence, never mislabel that region as the donated item.
      const {recipient,delivered,donor,place}=match.groups;
      if(place && !locality.test(place))break;
      if(/^[«“„"]/u.test(delivered) || (!/^ДСНС/iu.test(recipient) && /^\p{Lu}/u.test(delivered)))break;
      return {quote,recipient,delivered,donor};
    }
    if(!rescueReceipt.test(quote) && !/^(?:що\s+)?передано\s*:/iu.test(quote))continue;
    fallback ??= {quote};
  }
  return fallback;
}

// Broad words about innovation or communication are not a rescue case.
// Require equipment trials, a specific system in use, or a civil operation.
const innovation=/(?:випробува|протестува)(?:в|ла|ли|ло|но)(?!\p{L}).{0,70}(?<!\p{L})(?:робот(?:а|ів|изован[а-яіїєґ]+)?|датчик[а-яіїєґ]*|сенсор[а-яіїєґ]*)(?!\p{L})|tested.{0,65}(?:rescue robot|firefighting robot)/iu;
const rescueTool=/(?:гідравлічн\p{L}* (?:інструмент|ножиц)|пневматичн\p{L}* подуш|акустичн\p{L}* (?:прилад|систем)|пошуков\p{L}* (?:прилад|камер)|тепловізор|датчик\p{L}* диму|систем\p{L}* оповіщення|димов\p{L}* сповіщувач)/iu;
function usedRescueTool(line){
  if(!rescueTool.test(line) || /чутк|начебто|нібито|демонстраційн|навчальн|макет/iu.test(line))return false;
  const action=/(?<!\p{L})(?:рятувальники|пожежники|вогнеборці|фахівці ДСНС|ДСНС) (?:застосува|використа|встанови|випробува|протестува)(?:ли|ла) (?:нов\p{L}* |спеціальн\p{L}* )?/iu.exec(line);
  if(!action)return false;
  const tool=rescueTool.exec(line.slice(action.index+action[0].length));
  return tool?.index===0 && /деблокув|визвол|пошук|рятуван|гасіння|евакуаці|оповіщення|сповіщувач|попередження про пожеж/iu.test(line);
}
// Match the device and the completed civil action in a single clause.
// A phrase such as "за допомогою ... деблокували" is evidence even
// when there is no separate verb meaning "used". Do not infer the actor
// from an unrelated sentence, a photo credit, or a list of equipment.
const crew=String.raw`(?:рятувальники|надзвичайники|вогнеборці|пожежники|(?:фахівці|бійці|працівники|співробітники) (?:ГУ )?ДСНС)(?: (?:ДСНС|[а-яіїєґ’-]+(?:щини|ччини)|Волині|Закарпаття|Буковини))?`;
const accessSite=String.raw`(?:з (?:понівеченого |пошкодженого |деформованого )?(?:авто|автомобіля|автівки|машини|салону|підвалу|будинку|балкона) )?`;
const equipmentUse=String.raw`(?:за допомогою|з допомогою|з використанням|використовуючи|застосувавши|скориставшись)`;
const extractionTools=String.raw`(?:(?:спеціальн|гідравлічн|аварійно-рятувальн|рятувальн|акумуляторн)(?:ого|ий|их|і|им|ими) ){1,3}(?:інструмент(?:у|а|ів|ом|ами)?|ножиц(?:ь|і|ями)|обладнанням?|розтискач(?:а|ем|ів)?)`;
const heightTools=String.raw`(?:автодрабин[уи]|автопідіймача?|автопідйомника?|(?:пожежн|висувн|триколінн|автомобільн)(?:ої|у) (?:авто)?драбин[уи]|колінчастого підіймача)`;
const pumping=String.raw`(?:моторн(?:ої|их) помп(?:и)?|(?:пожежн(?:ої|их) )?мотопомп[иу]?|насосної станції)`;
const rescueSearch=String.raw`(?:тепловізора?|тепловізійн(?:ої камери|у камеру)|дрон(?:а|у)? з тепловізором|пошукової камери|акустичного приладу|ехолота?)`;
const fieldCases=[
  [extractionTools,String.raw`(?:деблокували|вивільнили|визволили|дістали|звільнили|вирізали|вилучили)`],
  [heightTools,String.raw`(?:врятували|евакуювали|зняли|спустили|вивели|дістали)`],
  [pumping,String.raw`(?:відкачали|відкачано|відкачували)`],
  [rescueSearch,String.raw`(?:знайшли|розшукали|виявили|відшукали|врятували)`],
].map(([tool,action])=>{
  const device=String.raw`${equipmentUse} ${tool}`;
  const verb=String.raw`${accessSite}${action}(?!\p{L})`;
  return {
    // The final alternative starts with the action and ends at the device.
    pattern:new RegExp(String.raw`(?<!\p{L})(?:(?:${crew},? ${accessSite}${device},?|${device},? ${crew}) ${verb}|${crew} ${action} [^,.;!?]{1,100} ${device}(?!\p{L}))`,'iu'),
    official:new RegExp(String.raw`^${device},? ${verb}`,'iu'),
    target:tool===pumping?/вод[иуа]|підтоплен/iu:/(?:воді[яї]|кермувальни|пасажир|постраждал|потерпіл|травмован|загибл|зникл|тіло|тіла|люд(?:ей|ин)|осіб|особу|чоловік|жін|дівчин|хлоп|дит|дітей|мешкан|турист|пенсіон|кота|собак)/iu,
  };
});
const fieldDevice=/драбин|підіймач|підйомник|мотопомп|моторн.{0,8}помп|насосн.{0,8}станці|інструмент|ножиць|ножиці|розтискач|обладнання|тепловіз|пошукової камери|акустичного приладу|ехолот/iu;
function equipmentInUse(line,origin){
  if(!fieldDevice.test(line)||!/(?:допомогою|з використанням|використовуючи|застосувавши|скориставшись)/iu.test(line))return false;
  if(/макет|навча|умовн|відпрацюва|демонстраці|показов|імітува|манекен|тренува|могли|можуть|тестов|ймовірно|начебто|…|\.{3}/iu.test(line))return false;
  const clause=line.replace(/^[\p{Extended_Pictographic}\uFE0F\u200D\s•▪#]+/u,'').replace(/\s+/gu,' ');
  return fieldCases.some(({pattern,official,target})=>{
    const match=pattern.exec(clause)||(origin==='dsns' && official.exec(clause));
    if(!match)return false;
    const tail=clause.slice(match.index+match[0].length).split(/[,;.!?]/u,1)[0];
    return target.test(match[0]+' '+tail);
  });
}
// A separate fire-service inventory can follow an explicit crew count below.
// Ukrainian "робота" alone can mean work.
const rescueRobot=/(?<!\p{L})(?:(?:пожежн|рятувальн|наземн)(?:ого робота|ий робот|их роботів)|(?:firefighting|fire-fighting|rescue) robots?)(?!\p{L})/iu;
const operation=/(?:гасіння|гасінні|пожеж[іуе]|пожежею|порятунк|евакуаці|гасили|extinguish|fighting a fire|rescue operation)/iu;
const completedUse=/(?<!\p{L})(?:(?:залучи|застосува|використа|задія)(?:в|ла|ли|ло|но)|залучено|deployed|used)(?!\p{L})/iu;
const equipmentList=/^(?:[1-9]\d{0,2}|дві|три|чотири|п[’ʼ']ять|шість|сім|вісім|дев[’ʼ']ять|десять)\s+одиниц(?:і|ь)\s+техніки\s+(?:та|і)$/iu;
const fireCrew=/^(?:за даними ДСНС(?: [а-яіїєґ’ʼ'-]+){0,3},[ \t]+)?вогонь[ \t]+гасили[ \t]+(?:понад[ \t]+)?[1-9]\d{0,2}[ \t]+(?:рятувальників|вогнеборців)\.$/iu;
function deployedRobot(line){
  const device=rescueRobot.exec(line);
  if(!device || !operation.test(line))return false;
  if(/^наземн/iu.test(device[0]) && !/(?:до|для|під час) гасіння|гасили пожежу/iu.test(line))return false;
  const action=completedUse.exec(line);
  if(!action || Math.abs(action.index-device.index)>90)return false;
  // Avoid connecting an unrelated crew or a planned purchase to the verb.
  if(action.index<device.index){
    const modifiers=line.slice(action.index+action[0].length,device.index).trim();
    if(equipmentList.test(modifiers))return /^залучили$/iu.test(action[0]) &&
      /^пожежного робота$/iu.test(device[0]) &&
      /^(?:[.!»”" )]*|[»”"],\s*[–—-]\s*(?:зазначили|повідомили) (?:рятувальники|вогнеборці)\.?)$/iu.test(line.slice(device.index+device[0].length));
    return !modifiers || modifiers.split(/\s+/).every(word=>
      /^(?:(?:модульн|наземн|нов|спеціальн|керован|дистанційн|українськ|перш)(?:ого|их|о)|двох|трьох|a|the|new|their|an|two|one|remote-controlled)$/iu.test(word));
  }
  const between=line.slice(device.index+device[0].length,action.index).trim();
  return !between || /^(?:[—–-]\s*такі сили|рятувальники|вогнеборці|ДСНС)$/iu.test(between);
}
// Quote the actual civil use, not a device mentioned in a separate
// headline, purchase notice or plan. A public alert is a capability, not
// evidence that any particular warning was delivered.
const serviceDevice=/обладнанням для (?:захисних споруд|укриттів)|тепловіз|застосунок|додаток|thermal (?:imaging|camera|drone)|wärmebildkamera|(?<!\p{L})dron(?:a)?(?!\p{L})/iu;
const searchInPolish=/(?<!\p{L})(?:dron pomógł odnaleźć zaginion(?:ego|ą) (?:\d{1,3}-latk[ęa]|osobę|turyst(?:ę|kę)|mężczyznę|kobietę|chłopca|dziewczynkę)|operatorzy strażackiego drona namierzyli [^.!?]{0,60}zaginiony|w zlokalizowaniu zaginion(?:ego|ej) odegrał operator drona z OSP)(?!\p{L})/iu;
const thermalTool=String.raw`(?:за допомогою|з використанням) (?:дрона з тепловізором|тепловізора|тепловізійної камери)`;
const thermalAction=String.raw`(?:обстежили|перевірили|знайшли|виявили|врятували) (?:(?:[а-яіїєґ’ʼ'-]+|\d+) ){0,3}(?:будинок|будівл|приміщення|осеред|люд|чоловіка|жінку|дитину|дітей|зникл)\p{L}*`;
const thermalRescue=new RegExp(String.raw`(?<!\p{L})(?:${thermalTool} ${thermalAction}|${thermalAction} ${thermalTool})(?!\p{L})`,'iu');
const englishSearch=/(?<!\p{L})firefighters (?:used (?:a )?thermal (?:imaging camera|camera|drone|imaging) to (?:locate|find|rescue)|(?:located|found|rescued)) (?:a|one|two|three|\d{1,2}) (?:missing )?(?:people|persons?|residents?|children|child|man|woman)(?!\p{L})/iu;
const germanInspection=/(?<!\p{L})(?:Feuerwehr (?:kontrollierte|überprüfte|untersuchte) (?:das Gebäude|das Haus|die Wohnung) mit (?:einer |der )?(?:Drohne mit )?Wärmebildkamera|Drohne mit Wärmebildkamera kam zum Einsatz, um (?:mögliche )?(?:weitere )?Brandherde aufzuspüren)(?!\p{L})/iu;
function serviceTechnology(line,origin){
  if(!serviceDevice.test(line) || /(?:^|[^\p{L}])(?:nie|rzekomo|jakoby|може|могли|начебто|навчальн\p{L}*|макет|nicht|kein\p{L}*|angeblich|übung|training|drill|reportedly|allegedly|hoax|fake)(?!\p{L})/iu.test(line))return false;
  if(/(?:фахівці ДСНС|рятувальники|представники ДСНС) ознайомилися з (?:\p{L}+ ){0,2}обладнанням для (?:захисних споруд|укриттів)/iu.test(line))return true;
  if(searchInPolish.test(line))return true;
  if(germanInspection.test(line))return true;
  const search=englishSearch.exec(line);
  if(search)return / used /iu.test(search[0]) || /^ (?:using|with) (?:a )?thermal (?:imaging camera|camera|drone|imaging)(?!\p{L})/iu.test(line.slice(search.index+search[0].length));
  const action=thermalRescue.exec(line);
  if(action){
    const before=line.slice(0,action.index);
    return /(?<!\p{L})(?:у ДСНС|рятувальники|пожежники|вогнеборці)\s+$/iu.test(before)
      || origin==='dsns' && !before.trim();
  }
  if(origin!=='dsns' && !/(?<!\p{L})ДСНС(?!\p{L})/iu.test(line))return false;
  return /(?:застосунок|додаток) (?:[«“"][^»”"]{1,40}[»”"] )?(?:інформує|попереджає|сповіщає) про (?:небезпечні |стихійні |та |й )*(?:погодні|метеорологічні) явища/iu.test(line)
    || /(?:застосунок|додаток) [«“"]?(?:112 Ukraine|цеПогода)[»”"]? (?:отримав (?:важливі )?оновлення|оновлено)(?!\p{L})/iu.test(line);
}
// A weather alert capability is often listed several bullet points
// after the product name. Match the official app, the list introduction
// and the feature in order within one source field, retaining the literal.
const weatherApp=/(?<!\p{L})(?:офіційний\s+)?(?:мобільний\s+)?(?:застосун(?:ок|ку|ка)|додат(?:ок|ку|ка))\s+(?:(?:від\s+)?(?:УкрГМЦ|Укргідрометцентру|Українського гідрометеорологічного центру)\s+)?[«“"„]?цеПогода(?!\p{L})[»”"]?/iu;
const weatherList=/(?:[ув]\s+(?:цьому\s+)?(?:застосунку|додатку)|з\s+його\s+допомогою)\s+(?:ви\s+)?(?:можна|можете|зможете)(?:\s*[:–—-]|[ \t]*\n)/iu;
const weatherAlert=/(?<!\p{L})отримувати\s+(?:офіційні\s+)?попередження\s+про\s+небезпечні\s+(?:(?:та|й|і)\s+стихійні\s+)?(?:погодні|метеорологічні)\s+явища(?!\p{L})/iu;
function weatherFeature(post){
  for(const value of articleFields(post)){
    const product=weatherApp.exec(value);
    if(!product)continue;
    const start=product.index+product[0].length;
    const intro=weatherList.exec(value.slice(start,start+350));
    if(!intro)continue;
    const list=start+intro.index+intro[0].length;
    const alert=weatherAlert.exec(value.slice(list,list+1100));
    if(!alert)continue;
    const end=list+alert.index+alert[0].length;
    const context=value.slice(Math.max(0,product.index-160),start+intro.index);
    if(post.origin!=='dsns' && !/УкрГМЦ|Укргідрометцентр|Українськ\p{L}+\s+гідрометеорологічн\p{L}+\s+центр/iu.test(context))continue;
    const between=value.slice(start,list+alert.index);
    if(unconfirmed.test(value.slice(product.index,end+1)) || /неофіційн/iu.test(context) ||
      /інш(?:ий|ому)|недоступн|застаріл|неофіційн|підпи(?:с|ш)|https?:\/\/|[«“"]/iu.test(between) ||
      /(?:застосун|додат)[а-яіїєґ]+/iu.test(value.slice(list,list+alert.index)))continue;
    // Long lists must not clip the actual alert text out of the excerpt.
    return end-product.index<=350?value.slice(product.index,end):alert[0];
  }
}
export function innovationQuote(post){
  if(!credible(post)||post.sample)return;
  const lines=passages(post);
  if(lines.some(line=>disputedRescue.test(line)||promotion.test(line)))return;
  const single=lines.find(line=>!unconfirmed.test(line) &&
    (innovation.test(line) || usedRescueTool(line) || deployedRobot(line) || serviceTechnology(line,post.origin) || equipmentInUse(line,post.origin)));
  if(single)return single;
  const feature=weatherFeature(post);
  if(feature)return feature;
  // Only pair a crew statement and an immediate equipment list within
  // one body paragraph. Never infer context from the title or another post.
  const body=articleFields(post,false).join('\n');
  if(!rescueRobot.test(body))return;
  for(const paragraph of body.split(/[\r\n;]/u)){
    const sentences=paragraph.trim().split(/(?<=[.!?])[ \t]+/u);
    for(let i=1;i<sentences.length;i++){
      const line=sentences[i];
      if(!/^Залучили[ \t]+/iu.test(line) || !fireCrew.test(sentences[i-1]))continue;
      const device=rescueRobot.exec(line);
      if(!device || !equipmentList.test(line.slice('Залучили'.length,device.index).trim()))continue;
      const quote=sentences[i-1]+' '+line;
      if(!unconfirmed.test(quote) && deployedRobot(quote))return quote;
    }
  }
}

// Group only the examples. Keep every independent publication in the totals.
function deploymentKey(p,body){
  const city=body.match(/(?<!\p{L})[УуВв]\s+([А-ЯІЇЄҐ][а-яіїєґ’'-]{2,})/u)?.[1];
  const times=[...new Set(body.match(/(?<!\d)(?:[01]\d|2[0-3]):[0-5]\d(?!\d)/g))].sort();
  if(city && times.length>=2)return JSON.stringify([p.publicationDay,city,times]);
  return null;
}

// Literal public feedback is separate from TypeSafe sentiment. Require the
// action and its target in the same sentence; never infer it from casualties.
const thanks=/(?<!\p{L})(?:дякую|дякуємо|подякува(?:в|ла|ли|ло)|вислови(?:в|ла|ли|ло) подяку) (?:працівникам |фахівцям |рятувальникам |співробітникам |бійцям )?(?:ГУ )?ДСНС(?!\p{L})/iu;
const complaint=/(?<!\p{L})(?:поскаржи(?:вся|лася|лись|лися)|подали скаргу|подав скаргу|подала скаргу) на (?:бездіяльність|дії|роботу|реагування) (?:працівників |рятувальників |підрозділів )?(?:ГУ )?ДСНС(?!\p{L})/iu;
export function publicFeedback(post){
  if(!credible(post))return;
  const body=articleFields(post).join('\n');
  if(!/дяку|подяк|скар/iu.test(body))return;
  // Corrections often follow the quoted claim in a different sentence.
  if(/спростува|спростов|неправд|фейк|не відповідає дійсності|не підтверди|непідтверджен|вигадк|маніпуляц|сарказм|іроні/iu.test(body))return;
  let result;
  for(const quote of passages(post)){
    if(unconfirmed.test(quote) || /жарт|іроні|сарка|запереч|помилков|маніпуляц/iu.test(quote))continue;
    const praise=thanks.test(quote), criticism=complaint.test(quote);
    if(!praise && !criticism)continue;
    const key=praise?'publicThanks':'publicComplaints';
    if(praise && /бездіяльн|недбал|байдуж|безвідповідальн|запізнен|ганьб|халатн|ігноруван|[🙄🤡]/iu.test(quote))return;
    if((praise && criticism) || (result && result.key!==key))return;
    if(quote.length<=360)result??={key,quote};
  }
  return result;
}
const targetedRequest=/(?<!\p{L})(?:надісла(?:в|ли|ла|но)|направи(?:в|ла|ли)|скерува(?:в|ла|ли)|подали|подала|подав)\s+(?:(?:журналістськ|інформаційн)(?:ий|і)\s+)?запит(?:и)?\s+(?:до\s+)?(?:(?:ГУ|Головного управління|обласного управління)\s+)?ДСНС(?!\p{L})/iu;
export function correspondenceQuote(post){
  return passages(post).find(line=>targetedRequest.test(line) && !unconfirmed.test(line));
}

function textSignals(raw,directMention){
  const fields=articleFields(raw),body=fields.join('\n');
  const usable=credible(raw) && /\p{L}/u.test(body);
  const mentions=usable && fields.some(directMention);
  const unitOnly=usable && !mentions && raw.origin!=='dsns' && fields.some(hasUnitMention);
  return {fields,body,usable,mentions,unitOnly};
}
// International coverage often names a local rescue service rather than DSNS.
const rescueService=body=>germanInspection.test(body) || /рятувальник|надзвичайник|вогнебор|пожежник|пожежн.{0,10}служб|цивільн.{0,8}захист|firefighters?|fire (?:and rescue )?service/iu.test(body);

// Discovery is evidence of collection only. Keep these observations outside
// the publication, sentiment, engagement, examples and TypeSafe populations.
function discoverySummary(rows,directMention,isMedia){
  const platforms=new Map(),topics=new Map();
  let mentions=0,mediaMentions=0;
  for(const raw of rows){
    platforms.set(raw.platform,(platforms.get(raw.platform)||0)+1);
    const signals=textSignals(raw,directMention);
    if(!signals.usable)continue;
    const official=raw.origin==='dsns';
    if(!official && signals.mentions){
      mentions++;
      if(isMedia(raw))mediaMentions++;
    }
    const related=official || signals.mentions || signals.unitOnly || rescueService(signals.body);
    for(const topic of publicationTopics(signals.fields,related))topics.set(topic,(topics.get(topic)||0)+1);
  }
  return {posts:rows.length,platforms:Object.fromEntries(platforms),mentions,media_mentions:mediaMentions,topics:Object.fromEntries(topics)};
}

export function archiveReport(snapshot,analysis,selection,now=new Date(),sources=[],commentEvidence=null) {
  const {period,platform,region,dsns}=selection, end=now.getTime();
  const hours={'24h':24,'48h':48,'7d':168,'30d':720};
  const start=period==='all'?null:period==='today'?startOfKyivDay(now):end-hours[period]*3600000;
  // The same archive identity can be visible in both feed views. Count the
  // latest non-sample row once, without modifying the verified source record.
  const isMedia=mediaLookup(sources), registered=registeredNotices(sources);
  const originalById=new Map(uniqueArchivePosts(snapshot.items).map(p=>[p.id,p]));
  const discoveries=[];
  const posts=[...originalById.values()].filter(p=>{
    if(p.sample || (platform!=='all' && platform!==p.platform) || (region!=='all' && region!==p.region) || (dsns && p.origin!=='dsns')) return false;
    const t=publicationTime(p.published_at || p.publishedAt);
    if(Number.isFinite(t))return t<=end && (start===null || t>=start);
    if(period==='24h'){
      const found=undatedDiscoveryTime(p);
      if(found>=start && found<=end)discoveries.push(p);
    }
    return start===null;
  }).map(item=>({...toPost(item),media:isMedia(item)}));
  const orderTime=p=>{const t=publicationTime(p.publishedAt);return Number.isFinite(t)?t:-Infinity;};
  posts.sort((a,b)=>orderTime(b)-orderTime(a)||a.id.localeCompare(b.id));
  const summary=enrichSummary({postsByDay:[]},posts,analysis);
  const {positive,neutral,negative}=summary.sentiment, classified=summary.ai.sentimentClassified;
  const percent=n=>classified?Math.round(1000*n/classified)/10:null;
  const evidence={informationNotices:[],civilNotices:[],top:[],positive:[],negative:[],critical:[],complaints:[],resonance:[],innovation:[],partners:[],civilEmergencies:[],officialCorrections:[],civilResponse:[]};
  evidence.publicThanks=[];evidence.publicComplaints=[];
  const narratives={positive:new Map(),negative:new Map()};
  const informationRisks=[],reputationRisks=[];
  const flagCoverage={critical:0,complaint:0,resonance:0,criticism:0};
  let mediaMentions=0, mediaArticles=0, reachLowerBound=null;
  const origins={general:0,dsns:0,unknown:0};
  const directMention=directMentionDetector(sources);
  const mentionCoverage={unit_only:0,media_unit_only:0,media_texts:0,media_examples:[]};
  const topicCoverage={readable:0,classified:0,overlap:0,verified:0};
  const reportTopics=new Map();
  const addTopic=(topic,p,verified)=>{
    const group=reportTopics.get(topic) || {topic,count:0,post_id:p.id,verified:false};
    if(verified && !group.verified){group.post_id=p.id;group.verified=true;}
    group.count++;
    reportTopics.set(topic,group);
  };
  const speakers=new Map();
  const videoSentiment={positive:0,neutral:0,negative:0};
  const videoChannels=new Map();
  const correspondence=[],negativeVideos=[],primary=[],other=[];
  const technologies=new Set(),deliveriesSeen=new Set();
  // Deduplicate the excerpt actually shown, across outlets and both feeds.
  // Preserve place and time when explicitly supplied for a deployment.
  const excerptKey=value=>value.normalize('NFC').toLocaleLowerCase('uk')
    .replace(/https?:\/\/\S+/gu,' ').replace(/[^\p{L}\d]+/gu,' ').trim();
  // Count attention to explicit DSNS mentions without inferring an opinion
  // from views, reactions or the language of an incident report.
  const discussion={mentions:0,comments:0,comment_posts:0,reactions:0,reaction_posts:0};
  let leadingDiscussion=0;
  let knownInteractions=0, measuredPosts=0, negativeMedia=0, mediaWithTone=0;
  let rebuttals=0, declarations=0;
  const topicPosts=new Map(), platforms=new Map(), platformMetrics=Object.create(null);
  const observedComments=Object.create(null);
  for(const p of posts) {
    origins[p.origin]++;
    const raw=originalById.get(p.id);
    const archived=commentEvidence?.get(p.id);
    const counter=discussionCounts.get(archived);
    const checked=publicationTime(raw.observed_at || raw.collected_at);
    const applicable=counter && counter.checked<=end && (start===null || counter.checked>=start)
      && (!p.commentsKnown || !Number.isFinite(checked) || counter.checked>=checked);
    const observed=Math.max(observedReplies(raw,archived,start,end),applicable?counter.count:0);
    const commentFloor=observed>p.commentsCount;
    const comments=Math.max(p.commentsCount,observed);
    if(commentFloor)observedComments[p.id]=observed;
    platforms.set(p.platform,(platforms.get(p.platform)||0)+1);
    const row=platformMetrics[p.platform] ||= {posts:0,likes:{known:0,total:0},comments:{known:0,total:0},
      shares:{known:0,total:0},views:{known:0,total:0}};
    row.posts++;
    // Sorted newest first. An uncertain publisher can contribute to the
    // volume but cannot serve as the source of the latest publication.
    if(!row.last_post_id && raw.source_match!=='search_query_only' && raw.capture_mode!=='search_preview'
        && Number.isFinite(publicationTime(p.publishedAt)))row.last_post_id=p.id;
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
    // Assess only the original publication. Interface labels and search
    // previews cannot stand in for a publisher's own wording.
    const {fields,body,usable,mentions,unitOnly}=textSignals(raw,directMention);
    if(unitOnly)mentionCoverage.unit_only++;
    if(mentions && p.origin!=='dsns'){
      discussion.mentions++;
      if(p.commentsKnown || commentFloor){
        discussion.comment_posts++;
        discussion.comments+=comments;
      }
      if(p.likesKnown){
        discussion.reaction_posts++;
        discussion.reactions+=p.likes;
      }
      if(comments+p.likes>leadingDiscussion && p.url && a?.relevance?.value!==false){
        leadingDiscussion=comments+p.likes;
        evidence.discussion=p.id;
      }
    }
    const media=p.media;
    if(media){
      mediaArticles++;
      if(usable)mentionCoverage.media_texts++;
      if(unitOnly)mentionCoverage.media_unit_only++;
      if(mentions){
        mediaMentions++;
        if(mentionCoverage.media_examples.length<3 && p.url &&
            !mentionCoverage.media_examples.some(ref=>ref.name===p.sourceName))
          mentionCoverage.media_examples.push({id:p.id,name:p.sourceName});
      }
    }
    for(const [key,{role,name}] of (usable?attributedSpeakers(raw):[])){
      const speaker=speakers.get(key) || {role,name,count:0,ids:[],reach_lower_bound:null};
      if(p.reachKnown)speaker.reach_lower_bound=Math.max(speaker.reach_lower_bound??0,p.reach);
      speaker.count++;
      // Daily selection still has to reject previews, unrelated speeches
      // and explicitly excluded posts before picking five source links.
      if(period==='24h' || speaker.ids.length<5)speaker.ids.push(p.id);
      speakers.set(key,speaker);
    }
    const subject=a?.topic?.value;
    const relevant=a?.relevance?.value !== false &&
      (p.origin==='dsns' || mentions || a?.relevance?.value===true);
    // toPost() adds interface notices even when the publisher provided no
    // content. Such records count as posts but cannot displace real examples.
    const examples=relevant?primary:other;
    if(examples.length<10 && usable && a?.relevance?.value!==false)
      examples.push(p.id);
    // Use attributed civil-protection notices and official corrections only.
    const emergencyService=/МЧС (?:России|РФ)|МЧС Москв/iu.test(p.sourceName);
    if(usable && a?.relevance?.value!==false && emergencyService && /павод|затоплен|подтоплен|наводнен|пожар|эвакуаци/iu.test(body)){
      const response=passages(raw).some(line=>/в результате обстрела|после обстрела|после атаки/iu.test(line) &&
        /эвакуировали|оказали помощь|спасли людей|потушили пожар/iu.test(line) && !/не |якобы|[?]/iu.test(line));
      const group=response?evidence.civilResponse:evidence.civilEmergencies;
      if(group.length<(response?2:5))group.push(p.id);
    }
    const source=usable?registered(raw):'';
    const counterDisinformation=source==='https://t.me/centercounteringdisinformation' || source==='https://t.me/spravdi';
    if(usable && a?.relevance?.value!==false && evidence.civilNotices.length<3 && (p.origin==='dsns' || media) &&
        evacuation.test(body) && noticeQuote(raw,'civilNotices'))evidence.civilNotices.push(p.id);
    if(usable && relevant){
      const official=p.origin==='dsns' || (mentions && (counterDisinformation || source==='https://t.me/mvs_ukraine'));
      if(official && /(?:спростовуємо|спростувала|спростували) (?:цю |поширену )?(?:неправдиву інформацію|фейк)|ця інформація не відповідає дійсності|(?:це|інформація є) (?:— )?фейк(?!\p{L})/iu.test(body) &&
          !/не спростув|не спростов|це (?:— )?фейк\?/iu.test(body)){
        rebuttals++;
        if(/пропаганд|ворож.{1,12}медіа|російськ.{1,12}(?:медіа|канал)/iu.test(body) && evidence.officialCorrections.length<3)evidence.officialCorrections.push(p.id);
      }
      if(/(?:електронн.{1,4}|щорічн.{1,4}) деклараці|деклараці.{1,4} (?:про доходи|посадов)/iu.test(body))declarations++;
      if(correspondence.length<3 && (/(?:інформаційн(?:ий|ого|і) запит|звернення громадян|письмове звернення|запит на публічну інформацію)/iu.test(body) ||
          (/запит/iu.test(body) && correspondenceQuote(raw))))
        correspondence.push(p.id);
      if(a?.sentiment?.value==null && (evidence.publicThanks.length<8 || evidence.publicComplaints.length<8)){
        const feedback=publicFeedback(raw);
        if(feedback && evidence[feedback.key].length<8 &&
            !(feedback.key==='publicComplaints' && a?.complaint?.value===false) &&
            !(feedback.key==='publicThanks' && a?.complaint?.value===true))evidence[feedback.key].push(p.id);
      }
    }
    // Prioritize a service-specific correction without using up one of
    // the separate slots for general information notices.
    if(counterDisinformation && a?.relevance?.value!==false && evidence.informationNotices.length<3 &&
        !evidence.officialCorrections.includes(p.id) && noticeQuote(raw,'informationNotices'))
      evidence.informationNotices.push(p.id);
    const civilProtection=relevant || rescueService(body);
    // Service relevance limits editorial examples, not the observable
    // subjects of the publication. Keep only one vote per topic and post.
    const subjects=usable?publicationTopics(fields,civilProtection||unitOnly):new Set();
    const assessedTopic=usable && Object.hasOwn(topicLabels,subject);
    if(assessedTopic && subject!=='other')subjects.add(subject);
    if(usable && a?.relevance?.value!==false){
      // Topic totals include every matching publication. The card limits
      // below and grouping of duplicate stories only affect the examples.
      const delivery=(civilProtection || subject==='partners' || brigade.test(body)) && completedTransfer.test(body)
        && partnerDelivery(raw,subject==='partners');
      const robot=rescueRobot.test(body);
      const search=searchInPolish.test(body);
      const weather=weatherApp.test(body);
      const techCandidate=civilProtection || robot || search || weather || subject==='innovation';
      const quote=techCandidate && (robot || weather || innovation.test(body) || serviceDevice.test(body) || rescueTool.test(body) || fieldDevice.test(body)) && innovationQuote(raw);
      const deployment=quote && robot && deployedRobot(quote);
      // A topic can count in the overview without proving a particular use.
      const technology=quote && (deployment || civilProtection || subject==='innovation' || searchInPolish.test(quote) || weather && weatherAlert.test(quote));
      if(delivery)subjects.add('partners');
      if(technology)subjects.add('innovation');

      if(delivery && evidence.partners.length<5){
        // Unstructured receipts can carry donor and item on separate lines.
        const key=excerptKey(delivery.delivered?delivery.quote:body);
        if(!deliveriesSeen.has(key))evidence.partners.push(p.id);
        deliveriesSeen.add(key);
      }
      if(technology && evidence.innovation.length<5){
        const event=deployment?deploymentKey(p,body):null;
        const key=event||excerptKey(quote);
        if(!technologies.has(key))evidence.innovation.push(p.id);
        technologies.add(key);
      }
    }
    if(usable){
      topicCoverage.readable++;
      if(assessedTopic && !subjects.size)subjects.add(subject);
      if(subjects.has(subject))topicCoverage.verified++;
      if(subjects.size)topicCoverage.classified++;
      if(subjects.size>1)topicCoverage.overlap++;
      for(const topic of subjects)addTopic(topic,p,topic===subject);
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
    if(media && ['positive','neutral','negative'].includes(tone)){
      mediaWithTone++;
      if(tone==='negative')negativeMedia++;
    }
    if(tone==='negative' && p.platform==='youtube' && negativeVideos.length<3)negativeVideos.push(p.id);
    if(Object.hasOwn(narratives,tone)){
      // Do not lose assessed examples without a subject, even if they fall
      // outside the five most recent individual items for this sentiment.
      const key=Object.hasOwn(topicLabels,topic)?topic:'unclassified';
      const bucket=narratives[tone], item=bucket.get(key) || {topic:key,count:0,post_id:p.id};
      item.count++;bucket.set(key,item);
    }
    if(['high','medium'].includes(a.risk?.value) && informationRisks.length<5)informationRisks.push(p.id);
    // General information risks and urgent events do not establish a risk to
    // DSNS's reputation. Keep only applicable complaints or assessed criticism.
    const dsnsTone=['positive','neutral','negative'].includes(tone);
    if(dsnsTone && (a.complaint?.value===true || tone==='negative' && ['high','medium'].includes(a.risk?.value)) &&
      reputationRisks.length<5)reputationRisks.push(p.id);
    if(Object.hasOwn(topicLabels,topic) && !topicPosts.has(topic)) topicPosts.set(topic,p.id);
    const matches={top:a.relevance?.value,critical:a.critical?.value,complaints:a.complaint?.value,resonance:a.resonance?.value,
      positive:a.sentiment?.value==='positive',negative:a.sentiment?.value==='negative'};
    if(usable){
      for(const [key,match] of Object.entries(matches))if(match===true && evidence[key].length<5)evidence[key].push(p.id);
    }
  }
  return {
    ...(period==='24h'?{daily:dailyContent(posts.map(p=>originalById.get(p.id)),selection,start,end,
      snapshot.partial || snapshot.live_degraded,speakers.values(),id=>assessment(analysis,id))}:{}),
    ...(snapshot.partial || snapshot.live_degraded ? {coverage:'partial'} : {}),
    filters:{period,platform,region,dsns,start:start===null?null:start/1000,end:end/1000},
    statistics:{posts:posts.length,origins,discussion,
      ...(discoveries.length?{undated_discoveries:discoverySummary(discoveries,directMention,isMedia)}:{}),
      mention_coverage:{...mentionCoverage,media_examples:mentionCoverage.media_examples.map(ref=>ref.id)},
      topic_coverage:topicCoverage,post_tone:summarizePostTone(posts,originalById),topic_count:reportTopics.size,media_mentions_lower_bound:mediaMentions,media_articles:mediaArticles,reach_lower_bound:reachLowerBound,video_sentiment:videoSentiment,
      video_channels:[...videoChannels.entries()].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0])).slice(0,5).map(([name])=>name),
      official_rebuttals:rebuttals,declaration_mentions:declarations,
      negative_media:mediaWithTone?negativeMedia:null,known_interactions:measuredPosts?knownInteractions:null,assessed:summary.ai.assessed,
      critical:flagCoverage.critical?summary.ai.critical:null,complaints:flagCoverage.complaint?summary.ai.complaints:null,
      criticism:flagCoverage.criticism?negative:null,
      resonance:flagCoverage.resonance?summary.ai.resonance:null,flag_coverage:flagCoverage,
      positive,neutral,negative,sentiment_classified:classified,negative_percent:percent(negative),positive_neutral_percent:percent(positive+neutral),
      sentiment_unclassified:summary.ai.sentimentUnclassified,unassessed:summary.ai.unassessed,
      sentiment_not_applicable:summary.ai.sentimentNotApplicable,sentiment_unknown:summary.ai.sentimentUncertain,
      engagement:!Object.keys(observedComments).length && posts.length && posts.every(p=>p.engagementKnown)?posts.reduce((n,p)=>n+p.likes+p.commentsCount,0):null},
    narratives:Object.fromEntries(Object.entries(narratives).map(([tone,topics])=>[tone,
      [...topics.values()].sort((a,b)=>b.count-a.count || a.topic.localeCompare(b.topic))])),
    evidence:{...evidence,informationRisks,reputationRisks,correspondence,negativeVideos},topics:summary.topics.slice(0,5).map(t=>({topic:t.topic,count:t.count,post_id:topicPosts.get(t.topic)})),
    speakers:[...speakers.values()].map(s=>({...s,ids:s.ids.slice(0,5)}))
      .sort((a,b)=>(period==='24h'?compareSpeakers(a,b):b.count-a.count)||a.name.localeCompare(b.name,'uk')),
    daily_topics:[...reportTopics.values()].sort((a,b)=>b.count-a.count || a.topic.localeCompare(b.topic)),
    recent:[...primary,...other].slice(0,10),platforms:[...platforms].map(([platform,posts])=>({platform,posts})),
    observed_comments:observedComments, platform_metrics:platformMetrics, generated_at:now.toISOString(),status:'draft',note:'Показники розраховано за публікаціями архіву. Оцінки TypeSafe враховано лише для перевірених версій публікацій.'
  };
}
