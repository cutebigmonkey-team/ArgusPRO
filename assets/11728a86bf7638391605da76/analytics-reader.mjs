// Private session adapter for the Analytics page only. Reports, posts,
// notifications and AI continue to require their own complete archive.
import {createWorkspaceData} from './workspace-data.mjs';
import {projectedRow} from './analytics-view.mjs';
import {recoverArchiveScores} from './analysis.mjs';

import {continuousDays} from './analytics-date.mjs';

// The owner-published overview covers both whole feeds. It must never
// answer a filtered query, claim TypeSafe coverage or stand in for posts.
function scoped(q){
  return ['from','to','region','unit','keyword'].some(key=>q.get(key)) ||
    ['platform','category'].some(key=>q.get(key)&&q.get(key)!=='all');
}
export function overviewReader(pointer,doc){
  const valid=ok=>{if(!ok)throw new Error('Некоректне зведення аналітики.');};
  const natural=n=>Number.isSafeInteger(n)&&n>=0;
  valid(doc?.format==='argus-analytics-overview-v1' &&
    pointer.tone_revision===doc.tone_revision &&
    ['base_sha256','live_sequence','live_sha256','generated_at'].every(key=>pointer[key]===doc[key]));
  const responses=new Map();
  let total=0;
  for(const origin of ['general','dsns']){
    const b=doc.summaries?.[origin];
    valid(b&&natural(b.totalPosts)&&natural(b.undatedPosts)&&natural(b.uniqueSources)&&b.uniqueSources<=b.totalPosts);
    total+=b.totalPosts;
    const count=b.totalPosts;
    for(const [metric,key] of [['views','totalViews'],['comments','totalComments'],['interactions','totalInteractions']]){
      const c=b.metricCoverage?.[metric];
      valid(c?.totalPosts===count&&natural(c.knownPosts)&&c.knownPosts<=count&&
        natural(c.completePosts)&&c.completePosts<=c.knownPosts&&(c.knownPosts?natural(b[key]):b[key]===null));
    }
    const classes=['positive','neutral','negative','unclassified'];
    const counts=t=>classes.map(k=>t?.[k]);
    const validateTone=t=>{
      const tone=counts(t);
      valid(tone.every(natural)&&tone.reduce((a,n)=>a+n,0)===count);
      const {estimated=0,supplemental=0}=t;
      valid(natural(estimated)&&natural(supplemental)&&estimated+supplemental<=count-t.unclassified);
    };
    validateTone(b.postTone);
    const postTone=pointer.tone_revision===2?b.postToneV2:b.postTone;
    if(pointer.tone_revision===2){
      validateTone(postTone);
      valid(classes.slice(0,3).every(key=>postTone[key]>=b.postTone[key]) &&
        postTone.unclassified+(postTone.estimated??0)===b.postTone.unclassified &&
        postTone.supplemental===b.postTone.supplemental);
    }
    valid(Array.isArray(b.platformBreakdown)&&b.platformBreakdown.every(p=>typeof p.platform==='string'&&natural(p.count))
      &&b.platformBreakdown.reduce((a,p)=>a+p.count,0)===count);
    valid(Array.isArray(b.regionBreakdown)&&b.regionBreakdown.every(r=>typeof r.region==='string'&&natural(r.count)));
    valid(Array.isArray(b.postsByDay)&&b.postsByDay.every(p=>/^\d{4}-\d{2}-\d{2}$/.test(p.date)&&Number.isFinite(Date.parse(p.date))&&natural(p.posts))
      &&b.postsByDay.reduce((a,p)=>a+p.posts,b.undatedPosts)===count);
    const days=new Map(b.postsByDay.map(p=>[p.date,p.posts]));
    valid(days.size===b.postsByDay.length);
    const dates=[...days.keys()].sort();
    const span=Date.parse(dates.at(-1))-Date.parse(dates[0]);
    const postsByDay=span>3660*86400000?b.postsByDay:continuousDays(days);
    const {totalPosts,undatedPosts,uniqueSources,totalViews,totalComments,totalInteractions,metricCoverage,
           platformBreakdown,regionBreakdown}=b;
    const body={overview:true,totalPosts,undatedPosts,uniqueSources,totalViews,totalComments,totalInteractions,
                metricCoverage,postTone,platformBreakdown,regionBreakdown,postsByDay};
    if(pointer.tone_revision===2 && b.postToneByDay!==undefined){
      valid(Array.isArray(b.postToneByDay)&&b.postToneByDay.length===days.size);
      const byDay=new Map(),remaining=counts(postTone);
      for(const entry of b.postToneByDay){
        const totals=counts(entry);
        valid(totals.every(natural)&&!byDay.has(entry.date)&&totals.reduce((a,n)=>a+n,0)===days.get(entry.date));
        totals.forEach((n,i)=>{remaining[i]-=n;});
        byDay.set(entry.date,entry);
      }
      valid(remaining.every(natural));
      body.postToneByDay=postsByDay.map(({date})=>byDay.get(date)??{date,positive:0,neutral:0,negative:0,unclassified:0});
    }
    if(origin==='dsns'){
      valid(Array.isArray(b.topPosts)&&b.topPosts.length<=5&&Array.isArray(b.topSources)&&b.topSources.length<=8);
      body.topPosts=b.topPosts.map(({text,sourceName,likes,commentsCount})=>{
        valid(typeof text==='string'&&typeof sourceName==='string'&&natural(likes)&&natural(commentsCount));
        return {text,sourceName,likes,commentsCount,engagementKnown:true};
      });
      body.topSources=b.topSources.map(({sourceId,sourceName,platform,count})=>{
        valid([sourceId,sourceName,platform].every(s=>typeof s==='string')&&natural(count));
        return {sourceId,sourceName,platform,count};
      });
    }
    responses.set(origin,JSON.stringify({status:200,body}));
  }
  valid(total<=pointer.rows);
  const unavailable=JSON.stringify({status:503,body:{error:'Завантажуємо дані для фільтрів…'}});
  return path=>{
    const [name,query]=path.split('?');
    if(name==='/fixtures/regions.json')return JSON.stringify({status:200,body:{regions:[],platforms:[],categories:[],dsnsUnits:[]}});
    if(name!=='/api/analytics/summary')return unavailable;
    const q=new URLSearchParams(query),origin=q.get('origin');
    if(scoped(q)||(origin==='general'&&q.get('includeUnmarked')!=='1'))return unavailable;
    return responses.get(origin)??unavailable;
  };
}

function retained(previous,next){
  if(!previous?.scores||!previous.snapshot.projection)return null;
  const before=new Map(previous.snapshot.items.map(row=>[row.id,projectedRow(row)]));
  const assessments=Object.create(null);
  for(const row of next.items){
    const score=previous.scores.assessments[row.id];
    const current=projectedRow(row), prior=before.get(row.id);
    if(score&&current&&prior&&(current.full===prior.full||current.stable===prior.stable&&score.archive_row))
      assessments[row.id]=score;
  }
  return {...previous.scores,assessments,reports:[],snapshot_sha256:next.snapshot_sha256};
}

export function createAnalyticsReader({drive,registry,notify,denied,fallback,visible,now=Date.now}){
  let epoch=0, view=null, flight=null, next=0, missing=false, recent=null;
  function reset(){
    epoch++;view?.controller.abort();
    view=null;flight=null;next=0;missing=false;recent=null;
  }
  function make(snapshot){
    const previous=view;
    previous?.controller.abort();
    const scores=retained(previous,snapshot);
    const state={snapshot,scores,controller:new AbortController(),sources:registry(),loading:false,
      scoreError:false,stale:false};
    state.read=createWorkspaceData(snapshot,scores,state.sources);
    view=state;
    notify();
    void score(state);
  }
  async function score(state){
    if(!state||state!==view||state.loading||state.snapshot.overview)return;
    state.loading=true;
    const {snapshot,controller}=state;
    let last=0,scheduled=null,queued=null;
    const apply=(value,partial)=>{
      if(view!==state||controller.signal.aborted)return;
      const prior=state.scores;
      if(partial||value?.incomplete)value=recoverArchiveScores(snapshot,{snapshot,analysis:prior},value);
      state.scores=value;
      if(snapshot.partial)state.read=createWorkspaceData(snapshot,value,state.sources);
      else state.read.replaceAnalyticsScores(value);
      last=now();
      notify();
    };
    const onVerified=value=>{
      if(view!==state)return;
      queued=value;
      if(scheduled!==null)return;
      const flush=()=>{scheduled=null;apply(queued,true);};
      if(!last||now()-last>=1500)flush();
      else scheduled=setTimeout(flush,1500-(now()-last));
    };
    try{
      const result=await drive.readAnalysis(snapshot,{signal:controller.signal,onVerified});
      if(view!==state)return;
      state.scoreError=!!result?.incomplete;
      if(result!==state.scores||last)apply(result,false);
    }catch(error){
      if(view!==state||controller.signal.aborted)return;
      if([401,403].includes(error.status)){reset();denied(error);return;}
      state.scoreError=true;
    }finally{
      clearTimeout(scheduled);
      if(view===state){state.loading=false;notify();}
    }
  }
  function useRecent(items){
    if(!visible()||view?.snapshot.overview||view?.snapshot.projection||!items?.length||items===recent||view?.loading)return;
    recent=items;
    // The receipt reader may recover additional rows. Its private copy must
    // never append these to a feed, a report, or the published projection.
    make({partial:true,items:items.slice(),packages:[],updated_at:null});
  }
  // Retry the small pointer after a transient error. A verified recent
  // projection can still serve both tabs and all filters in the meantime.
  function needsArchive(){
    const snapshot=view?.snapshot;
    return visible()&&((missing&&!(snapshot?.projection&&snapshot.toneRevision===2))||
      now()-Date.parse(snapshot?.updated_at)>900000);
  }
  function refresh(force=false){
    if(flight)return flight;
    if(!force&&now()<next){
      if(needsArchive())fallback();
      return;
    }
    const session=epoch;
    let deferred=false;
    const previous=view?.snapshot.projection?view.snapshot:null;
    flight=(async()=>{
      try{
        const snapshot=await drive.readAnalyticsView(previous,async(p,_generation,fetchOverview)=>{
          if(session!==epoch||previous)return;
          if(view?.snapshot.overview){
            const prior=view.snapshot;
            if(p.live_sequence<prior.liveSequence||(p.live_sequence===prior.liveSequence&&p.live_sha256!==prior.live_sha256)
              ||Date.parse(p.generated_at)<Date.parse(prior.updated_at))throw new Error('Застаріле зведення.');
            if(p.generated_at===prior.updated_at)return;
          }
          if(!p.overview)return;
          try{
            const doc=await fetchOverview(p.overview);
            if(session!==epoch||view?.snapshot.projection||view?.filtered)return;
            const read=overviewReader(p,doc);
            view?.controller.abort();
            view={snapshot:{overview:true,updated_at:p.generated_at,liveSequence:p.live_sequence,live_sha256:p.live_sha256},
              controller:new AbortController(),read,loading:false,stale:false};
            notify();
          }catch(error){
            if([401,403].includes(error.status))throw error;
            // A missing optional overview never prevents validated part reads.
          }
        },()=>session===epoch&&visible());
        if(session!==epoch)return;
        if(snapshot===undefined){deferred=true;return;}
        missing=!snapshot;
        if(snapshot&&snapshot!==previous)make(snapshot);
        else if(view){
          view.stale=missing;
          void score(view);
        }
      }catch(error){
        if(session!==epoch)return;
        if([401,403].includes(error.status)){reset();denied(error);return;}
        missing=true;
        if(view)view.stale=true;
      }finally{
        if(session===epoch){
          flight=null;
          next=deferred?0:now()+(missing?30000:60000);
          if(needsArchive())fallback();
          notify();
        }
      }
    })();
    return flight;
  }
  function current(){
    if(!view)return null;
    const sources=registry();
    if(view.snapshot.overview)return view;
    if(view.sources!==sources){
      view.sources=sources;
      view.read=createWorkspaceData(view.snapshot,view.scores,view.sources);
    }
    if(view.snapshot.partial&&view.read!==view.tracked){
      const state=view, read=view.read;
      state.tracked=state.read=path=>{
        if(path.startsWith('/api/analytics/summary')&&scoped(new URLSearchParams(path.split('?')[1])))state.filtered=true;
        return read(path);
      };
    }
    return view;
  }
  return {refresh,reset,useRecent,current};
}

export function syncViewNotice(root,view,en,checking){
  const main=root.querySelector('[data-argus-on-argus-live-analytics]');
  if(!main)return;
  let notice=main.querySelector('.analytics-asof');
  if(!view){notice?.remove();return;}
  if(!notice){
    notice=document.createElement('div');
    notice.className='analytics-asof feed-sync-notice';
    notice.setAttribute('role','status');
    main.firstElementChild?.after(notice);
  }
  const {snapshot,loading,scoreError,stale}=view;
  const when=snapshot.updated_at&&new Date(snapshot.updated_at).toLocaleString(en?'en-GB':'uk-UA',
    {timeZone:'Europe/Kyiv',day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'});
  const label=snapshot.partial
    ?(en?'Partial results from verified posts. Filters apply to this sample.':'Попередні дані за частиною перевірених постів. Фільтри діють у межах вибірки.')
    :(en?'Archive as of '+when+' Kyiv time.':'Архів станом на '+when+' за Києвом.');
  const detail=checking?(en?' Checking the archive in the background.':' У фоні перевіряємо архів.'):
    stale||snapshot.partial?(en?' Waiting for the latest data.':' Очікуємо оновлення даних.'):'';
  const scores=snapshot.overview?(en?' Loading filters and verified TypeSafe scores.':' Завантажуємо фільтри й перевірені оцінки TypeSafe.'):
    scoreError?(en?' Some TypeSafe scores may be missing.':' Частина оцінок TypeSafe може бути недоступною.'):
    loading?(en?' Updating TypeSafe scores.':' Оновлюємо оцінки TypeSafe.'):'';
  const message=label+detail+scores;
  if(notice.textContent!==message)notice.textContent=message;
}
