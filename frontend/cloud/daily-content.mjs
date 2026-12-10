import {selectDailyEvents} from './daily-events.mjs';
import {publicSources} from './daily-sources.mjs';

const rescue=/ДСНС|рятувальни[кц]|вогнебор|пожежник|служб\p{L}* України з надзвичайних ситуацій/iu;
const credible=post=>post.source_match!=='search_query_only' && post.capture_mode!=='search_preview';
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

function dailySpeakers(people,byId,refs){
  const result=new Map();
  for(const source of refs){
    if(!source.speaker)continue;
    const [name,role]=source.speaker;
    const person=result.get(name)||{name,role,count:0,ids:[]};
    person.ids.push(source.id);
    person.count++;
    result.set(name,person);
  }
  for(const person of people){
    const service=/ДСНС/iu.test(person.role);
    const ids=person.ids.filter(id=>{
      const p=byId.get(id);
      return p && (service || rescue.test([p.title,p.text,p.content].join(' ')));
    });
    if(!ids.length)continue;
    const prior=result.get(person.name);
    const joined=unique([...(prior?.ids||[]),...ids]);
    const count=(service && ids.length===person.ids.length?person.count:ids.length)+joined.length-ids.length;
    result.set(person.name,{name:person.name,role:prior?.role||person.role,count,ids:joined.slice(0,5)});
  }
  return [...result.values()].sort((a,b)=>b.count-a.count);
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
      [p.title,p.text,p.content].some(v=>typeof v==='string' && /\p{L}/u.test(v)));
    if(p)events.push({id:p.id});
  }
  return {events,references:refs,speakers:dailySpeakers(people,byId,refs)};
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
