import {selectDailyEvents,credible,articleFields} from './daily-events.mjs';
import {publicSources} from './daily-sources.mjs';

const rescue=/ДСНС|рятувальни[кц]|вогнебор|пожежник|служб\p{L}* України з надзвичайних ситуацій/iu;
const unique=ids=>[...new Set(ids)];
function address(url){
  try{
    const u=new URL(url);
    if(u.protocol!=='https:')return '';
    return u.origin+u.pathname.replace('/amp/','/').replace(/\/$/,'');
  }catch{return '';}
}

// Supplement only an unfiltered, complete daily selection with a matching
// public citation. Never populate an empty archive, or revive rejected posts.
function references(posts,selection,start,end,partial,rejected){
  if(partial || selection.platform!=='all' || selection.region!=='all' || selection.dsns)return [];
  const current=publicSources.filter(ref=>Date.parse(ref.published_at)>=start && Date.parse(ref.published_at)<=end);
  if(!current.length)return [];
  const excluded=new Set(rejected.map(p=>address(p.url)));
  const matches=new Map(posts.map(p=>[address(p.url),p.id]));
  const eligible=current.filter(ref=>!excluded.has(address(ref.url)));
  if(!eligible.some(ref=>matches.has(address(ref.url))))return [];
  return eligible.map(ref=>{
    const archiveId=matches.get(address(ref.url));
    return {...ref,id:archiveId||'citation:'+ref.url,...(archiveId?{archiveId}:{})};
  });
}

// Use the attributed office, never a name or an agency mentioned in the
// surrounding story. Sort before selecting the four visible speaker cards.
const deputy=String.raw`(?:(?:перший|перша) )?заступни(?:к|ця)`;
const acting=String.raw`(?:(?:т\. ?)?в\. ?о\.|(?:тимчасово )?виконувач(?:ка)? обов[’ʼ']язків)`;
const head=String.raw`(?:голова|очільник|очільниця|керівник|керівниця)`;
const dsns=String.raw`(?:${head}|(?:${deputy}|${acting}) голови) (?:ДСНС|Державної служби(?: України)? з надзвичайних ситуацій)`;
const mvs=String.raw`(?:(?:міністр|міністерка|(?:${deputy}|${acting}) міністра) (?:внутрішніх справ|МВС)|(?:${head}|глава|державний секретар|держсекретар|${deputy} голови) (?:МВС|Міністерства внутрішніх справ))`;
export const leadershipOffice='(?:'+dsns+'|'+mvs+')';
const leadership=[dsns,mvs].map(role=>new RegExp('^'+role+'(?: України)?$','iu'));
function speakerPriority(role){
  const rank=leadership.findIndex(pattern=>pattern.test(role));
  return rank<0?leadership.length:rank;
}
export const compareSpeakers=(a,b)=>speakerPriority(a.role)-speakerPriority(b.role)||b.count-a.count;

// Grouping and passage selection must agree on both name and office.
export function speakerKey(name,role){
  const canonical=role.toLocaleLowerCase('uk').replace(/ україни$/u,'')
    .replace(/державної служби(?: україни)? з надзвичайних ситуацій$/u,'дснс')
    .replace('головного управління дснс','гу дснс').replace(/дснс(?: україни)? [ув] /u,'дснс у ')
    .replace(/(?:міністерства )?внутрішніх справ$/u,'мвс').replace(/^держсекретар мвс$/u,'державний секретар мвс')
    .replace(/^(?:глава|очільник|очільниця|керівник|керівниця|голова|міністр|міністерка) (мвс|дснс)$/u,'керівник $1');
  return name+'|'+canonical;
}

function dailySpeakers(people,byId,refs){
  // Preserve distinct regional offices, even when two speakers share a
  // name. A matching editorial citation and its archive row count once.
  const result=new Map();
  for(const source of refs){
    if(!source.speaker)continue;
    const [name,role]=source.speaker,identity=speakerKey(name,role);
    const person=result.get(identity)||{name,role,ids:new Set()};
    person.ids.add(source.id);
    result.set(identity,person);
  }
  for(const {name,role,ids} of people){
    // The archive reader requires an explicit evacuation statement from
    // the ombudsman, even when it does not mention a specific rescue unit.
    const service=speakerPriority(role)<leadership.length || /ДСНС|Державної служби(?: України)? з надзвичайних ситуацій|омбудсмен|уповноважен(?:ий|а) .* з прав людини/iu.test(role);
    const eligible=ids.filter(id=>{
      const p=byId.get(id);
      return p && (service || rescue.test(articleFields(p).join(' ')));
    });
    if(!eligible.length)continue;
    const identity=speakerKey(name,role);
    const person=result.get(identity)||{name,role,ids:new Set()};
    for(const id of eligible)person.ids.add(id);
    result.set(identity,person);
  }
  return [...result.values()].map(({name,role,ids})=>({name,role,count:ids.size,ids:[...ids].slice(0,5)}))
    .sort(compareSpeakers);
}

// Only first-party service notices qualify here. Keep them separate from
// named speakers and TypeSafe scores. Rows are already ordered newest first.
function serviceStatements(posts,events){
  const ids=[],publishers=new Set(),seen=new Set(),used=new Set(events.map(e=>e.id));
  for(const post of posts){
    if(post.origin!=='dsns' || used.has(post.id) || !address(post.url))continue;
    const source=String(post.source_name||post.sourceName||'').trim();
    if(!source||publishers.has(source))continue;
    const content=articleFields(post).filter(v=>v.trim().length>=32).sort((a,b)=>b.length-a.length)[0];
    if(!content)continue;
    const key=content.slice(0,500).toLocaleLowerCase('uk').replace(/https?:\/\/\S+/gu,'')
      .replace(/[^\p{L}\d]+/gu,' ').trim();
    if(seen.has(key)||!/попереджа|наголошу|нагаду|інформує|поясн|звертає|заклика|повідомля|рекоменду|провел|рятувальни|допомогли|ліквідува|врятува|загасил|евакуюва|пожежн/iu.test(key)||
       /реклам|збір коштів|підпишіться на канал|номер картки/iu.test(key))continue;
    ids.push(post.id);
    seen.add(key);publishers.add(source);
    if(ids.length===3)break;
  }
  return ids;
}

// Separate a documented project from a transfer of goods, and a crew
// inventory from a novel technology. Only cite in-window original texts.
const rejectedUse=/фейк|спростув|спростов|неправдив|не підтвер|не відповідає дійсності|нібито|начебто|рекламн|збір коштів|номер картки/iu;
const unsupported=/(?<!\p{L})(?:не|якщо|можливо|нібито|начебто|плану\p{L}*|буде|будуть|могли|мають намір|просять|обіця\p{L}*)(?!\p{L})|\?/iu;
const equipmentCount=/(?<![\d.,])([1-9]\d{0,3})\s+одиниц(?:я|ю|і|ь)\s+(?:спеціальної |пожежної |пожежно-рятувальної )?техніки(?!\p{L})/iu;
const equipmentUse=/(?<!\p{L})(?:працювал[оиа]|залуч(?:или|ено|алось|илися|алися|али|алося)|задія(?:ли|но)|використа(?:ли|но)|гасили|ліквідовували)(?!\p{L})/iu;
const campaign=/(?<!\p{L})(?:спец)?(?:про[єе]кт|кампані|програм|ініціатив|тренінг|кейс(?= [«“"]))\p{L}*/iu;
const partnership=/(?<!\p{L})за (?:фінансової |технічної |організаційної )?підтримки\s+([^\s,.;:!?()]+)/iu;
const completedProject=/(?<!\p{L})(?:створен\p{L}*|створили|створила|провели|відбувся|відбулася|розробили|реалізува(?:ли|ла|в)|реалізовано|впровадили|запустили|запустила|презентува(?:ли|ла|в)|здобу(?:в|ла|ли))(?!\p{L})/iu;
function documentedSupport(posts){
  const teams=[],projects=[],cases=new Set();
  for(const post of posts){
    if(!address(post.url))continue;
    const fields=articleFields(post);
    if(fields.some(v=>rejectedUse.test(v)))continue;
    for(const raw of fields){
      if(!/техніки|підтримки/iu.test(raw))continue;
      const body=raw.replace(/\s+/gu,' ').trim();
      if(post.origin!=='dsns' && !/ДСНС/iu.test(body))continue;
      if(!teams.length && equipmentCount.test(body)){
        for(const line of body.split(/(?<=[.!?])\s+|;\s*/u)){
          const match=equipmentCount.exec(line);
          if(!match || line.length>295 || !equipmentUse.test(line) || !/ДСНС|рятувальник|вогнебор/iu.test(line) ||
             unsupported.test(line)||/навчан|відпрац|тренув|умовн|підготували|придбали|закупил|передал|подарув|отримал|…|\.\.\./iu.test(line))continue;
          teams.push({id:post.id,quote:line});
          break;
        }
      }
      if(projects.length>=2 || !campaign.test(body))continue;
      const support=partnership.exec(body);
      if(!support || !/[А-ЯІЇЄҐA-Z]/u.test(support[1][0]))continue;
      // Internal periods in an organization's name are common. Stay
      // within one short, self-contained passage and require the office,
      // project, named partner and action together.
      const before=body.slice(Math.max(0,support.index-320),support.index);
      const local=before.split(/(?<=[.!?])\s+(?=[А-ЯІЇЄҐа-яіїєґ0-9«“"])/u).at(-1);
      if(!campaign.test(local))continue;
      const start=support.index-local.length;
      const rest=body.slice(support.index+support[0].length);
      const stop=rest.search(/[.!?](?=\s|$)|\s[—–]\s/u);
      const end=support.index+support[0].length+(stop<0?rest.length:stop+(rest[stop]===' '?0:1));
      const passage=body.slice(start,end).trim().replace(/,$/u,'');
      if(!passage || passage.length>420 || !/ДСНС/iu.test(passage) ||
         unsupported.test(passage)||!completedProject.test(passage)||/…|\.\.\.|https?:|підтримки населення/iu.test(passage))continue;
      const name=passage.match(/[«“"]([^»”"]{4,80})[»”"]/u)?.[1];
      const key=(support[1]+' '+(name||passage)).toLowerCase().replace(/[^\p{L}\d]+/gu,' ');
      if(cases.has(key))continue;
      cases.add(key);
      projects.push({id:post.id,quote:passage});
    }
    if(teams.length&&projects.length===2)break;
  }
  return {teams,projects};
}

// The caller has already de-duplicated archive revisions and applied the
// exact rolling cutoff. The same archive remains the sole basis for totals.
export function dailyContent(rows,selection,start,end,partial,people,score){
  const posts=[],rejected=[];
  for(const row of rows){
    if(!credible(row) || score(row.id)?.relevance?.value===false)rejected.push(row);
    else posts.push(row);
  }
  const refs=references(posts,selection,start,end,partial,rejected);
  const byId=new Map(posts.map(p=>[p.id,p]));
  const events=refs.filter(r=>r.event).map(({id,event:[location,title,summary]})=>({id,location,title,summary}));
  if(events.length<5){
    for(const event of selectDailyEvents(posts)){
      if(!events.some(row=>row.id===event.id))events.push(event);
      if(events.length===5)break;
    }
  }
  // A scored official item can have no event keywords. Never backfill
  // unused places with unrelated posts merely because they are recent.
  if(!events.length){
    const p=posts.find(p=>score(p.id)?.relevance?.value===true &&
      articleFields(p).some(v=>typeof v==='string' && /\p{L}/u.test(v)));
    if(p)events.push({id:p.id});
  }
  const speakers=dailySpeakers(people,byId,refs);
  const statements=speakers.length?[]:serviceStatements(posts,events);
  return {events,references:refs,speakers,statements,...documentedSupport(posts)};
}

// Project the selected examples into the existing slots. The original
// report, source rows and TypeSafe evidence remain untouched for approval.
export function dailyView(report,items){
  const daily=report.daily;
  if(!daily)return report;
  const refs=daily.references;
  const evidence={...report.evidence};
  const citations=new Map();
  for(const ref of refs){
    citations.set(ref.id,ref);
    if(!ref.archiveId)items.set(ref.id,{id:ref.id,url:ref.url,published_at:ref.published_at,
      source_name:ref.source_name,platform:'website'});
  }
  for(const [key,field] of [['innovation','technology'],['partners','delivery'],['civilEmergencies','civil'],['publicThanks','thanks']]){
    const ids=refs.filter(ref=>ref[field]).map(ref=>ref.id);
    evidence[key]=unique([...ids,...(evidence[key]||[])]);
  }
  evidence.editorialRisks=refs.filter(r=>r.risk).map(r=>r.id);
  return {...report,evidence,citations,speakers:daily.speakers};
}
