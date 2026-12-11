// Private session adapter for the Analytics page only. Reports, posts,
// notifications and AI continue to require their own complete archive.
import {createWorkspaceData} from './workspace-data.mjs';
import {projectedRow} from './analytics-view.mjs';
import {recoverArchiveScores} from './analysis.mjs';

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
    if(!state||state!==view||state.loading)return;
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
    if(!visible()||view?.snapshot.projection||!items?.length||items===recent||view?.loading)return;
    recent=items;
    // The receipt reader may recover additional rows. Its private copy must
    // never append these to a feed, a report, or the published projection.
    make({partial:true,items:items.slice(),packages:[],updated_at:null});
  }
  function refresh(force=false){
    if(flight)return flight;
    if(!force&&now()<next){
      if(visible()&&(missing||now()-Date.parse(view?.snapshot.updated_at)>900000))fallback();
      return;
    }
    const session=epoch;
    const previous=view?.snapshot.projection?view.snapshot:null;
    flight=(async()=>{
      try{
        const snapshot=await drive.readAnalyticsView(previous);
        if(session!==epoch)return;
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
          next=now()+(missing?30000:60000);
          if(visible()&&(missing||now()-Date.parse(view?.snapshot.updated_at)>900000))fallback();
          notify();
        }
      }
    })();
    return flight;
  }
  function current(){
    if(!view)return null;
    const sources=registry();
    if(view.sources!==sources){
      view.sources=sources;
      view.read=createWorkspaceData(view.snapshot,view.scores,view.sources);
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
  const scores=scoreError?(en?' Some TypeSafe scores may be missing.':' Частина оцінок TypeSafe може бути недоступною.'):
    loading?(en?' Updating TypeSafe scores.':' Оновлюємо оцінки TypeSafe.'):'';
  const message=label+detail+scores;
  if(notice.textContent!==message)notice.textContent=message;
}
