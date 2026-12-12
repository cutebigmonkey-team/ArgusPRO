import {cleanTemplate,fillReport,safeUrl} from './daily-document.mjs';
export {cleanTemplate,fillReport};
import {assessment,analysisForArchive,recoverArchiveScores} from './analysis.mjs';
import {uniqueArchivePosts} from './workspace-data.mjs';
import {archiveReport,readReportComments} from './archive-report.mjs';
import {publicationTime,undatedDiscoveryTime} from './analytics-date.mjs';
import {syncArchiveProgress} from './analytics-preview.mjs';
const REVIEW = '—';
const PERIODS = Object.freeze({daily:'24h'});

// datetime-local supplies a wall clock without an offset. Interpret it in
// Kyiv even on a device abroad. A DST gap or overlap is not a unique instant.
const kyivClock=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/Kyiv',
  year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
export function kyivReportCutoff(value,now=new Date()){
  if(!value)return now;
  const wall=Date.parse(value+'Z');
  if(!/^\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?$/.test(value) || !Number.isFinite(wall) ||
     !new Date(wall).toISOString().startsWith(value))throw new Error('Укажіть повну дату й час за Києвом.');
  const local=at=>{
    const p=Object.fromEntries(kyivClock.formatToParts(at).map(({type,value})=>[type,Number(value)]));
    return Date.UTC(p.year,p.month-1,p.day,p.hour,p.minute,p.second);
  };
  const candidates=new Set();
  for(const day of [wall-86400000,wall+86400000]){
    const instant=wall-(local(day)-day);
    if(local(instant)===wall)candidates.add(instant);
  }
  if(candidates.size!==1)throw new Error('Під час переведення годинника цей час пропущено або він повторюється. Виберіть іншу годину.');
  const end=new Date([...candidates][0]);
  if(end>now)throw new Error('Кінець періоду не може бути в майбутньому.');
  return end;
}

// Match the registry fields used for media attribution. Ignore health,
// polling timestamps and other unrelated changes to a source.
function reportSourceRevision(sources){
  return JSON.stringify(sources.map(s=>[s?.id,s?.platform,s?.url,s?.category,s?.origin,
    Array.isArray(s?.references)?s.references.filter(r=>r?.kind==='verified_public_profile'||r?.kind==='discovered_public_channel')
      .map(r=>JSON.stringify(r.kind==='verified_public_profile'?[r.kind,r.owner_kind]:[r.kind,r.url,r.verified_at]))
      .sort():[]]).map(row=>JSON.stringify(row)).sort());
}

// Ignore catalog timestamps and unrelated scores so routine workspace
// refreshes do not keep rebuilding the document.
function reportScoreRevision(recent,analysis) {
  const rows=new Map();
  for(const post of recent.items){
    if(post.sample || !assessment(analysis,post.id))continue;
    const score=analysis.assessments[post.id];
    rows.set(post.id,[score.content_sha256,score.updated_at,score.excerpt,
      ...['topic','sentiment','risk','relevance','critical','complaint','resonance'].map(key=>score.assessments[key]?.value)]);
  }
  return JSON.stringify([...rows].sort(([a],[b])=>a.localeCompare(b)));
}

// Keep the latest real revision before filtering by time.
function reportWindow(snapshot,cutoff,includeDiscoveries=false){
  const end=cutoff.getTime(),start=end-86400000;
  const items=uniqueArchivePosts(snapshot.items).filter(post=>{
    const published=publicationTime(post.published_at || post.publishedAt);
    // Preserve discoveries for the separate note only. Score recovery
    // continues to use the strict publication window.
    const at=includeDiscoveries && !Number.isFinite(published)?undatedDiscoveryTime(post):published;
    return Number.isFinite(at) && at>=start && at<=end;
  });
  return {...snapshot,items};
}

// A verified journal page can bring an earlier publication or a corrected
// observation without any new TypeSafe score. Compare only the frozen window.
function changedWindow(prior,next) {
  if(prior.length!==next.length)return true;
  const index=new Map(prior.map(row=>[row.id,row]));
  return next.some(row=>{
    const old=index.get(row.id);
    return !old || (old!==row && JSON.stringify(old)!==JSON.stringify(row));
  });
}

// A short feed can be much smaller than the publications already read for
// the same journal head. Never combine forks or declare this window complete.
export function growingWindow(prior,preview,cutoff){
  const before=prior.snapshot;
  if(!before.partial || !preview?.sha || !Number.isSafeInteger(preview.last) || preview.last<=0 ||
     preview.sha!==before.live_sha256 || preview.last!==before.liveSequence)return null;
  const merged=[...before.items];
  for(const row of preview.rows())merged.push(row);
  // Resolve revisions and alias links BEFORE filtering by publication time.
  const {items}=reportWindow({items:merged},cutoff,true);
  const snapshot={items,packages:[],partial:true,live_sha256:preview.sha,liveSequence:preview.last};
  return {...prior,snapshot,analysis:matchingAnalysis(prior,items)};
}

function matchingAnalysis(prior,items){
  let analysis=prior.analysis;
  if(analysis){
    const originals=new Map(prior.snapshot.items.map(p=>[p.id,p]));
    const assessments=Object.create(null);
    for(const p of items){
      if(!assessment(analysis,p.id))continue;
      const old=originals.get(p.id);
      if(old===p || (old && JSON.stringify(old)===JSON.stringify(p)))assessments[p.id]=analysis.assessments[p.id];
    }
    analysis={...analysis,assessments,reports:[],incomplete:true};
  }
  return analysis;
}

// An ongoing replay can start before the latest feed was written. In that
// case, show a larger self-contained journal preview, never a union of two
// heads. Keep the feed's exact minimum position for the completion check.
export function progressWindow(prior,preview,cutoff,shown,current){
  const before=prior.snapshot;
  if(preview?.last===before.liveSequence)return growingWindow(prior,preview,cutoff);
  if(current?.requiredHead && (preview?.last<current.liveSequence ||
    (preview?.last===current.liveSequence && preview.sha!==current.live_sha256)))return null;
  if(!before.partial || !before.live_sha256 || !Number.isSafeInteger(before.liveSequence) ||
     !preview?.sha || !Number.isSafeInteger(preview.last) || preview.last<=0 ||
     preview.last>=before.liveSequence || typeof preview.baseRows!=='function')return null;
  const isolated={snapshot:{items:preview.baseRows(),partial:true,
    liveSequence:preview.last,live_sha256:preview.sha},analysis:null};
  const expanded=growingWindow(isolated,preview,cutoff);
  const dated=expanded.snapshot.items.filter(p=>Number.isFinite(publicationTime(p.published_at || p.publishedAt))).length;
  const continuing=current?.requiredHead && current.liveSequence===preview.last && current.live_sha256===preview.sha;
  if(!continuing && dated<=shown)return null;
  expanded.analysis=matchingAnalysis(prior,expanded.snapshot.items);
  // Reply counters are separate verified observations. Reuse them only
  // if the original parent (including its aliases and time) is identical.
  if(prior.commentEvidence?.size){
    const parents=new Map(before.items.filter(p=>prior.commentEvidence.has(p.id)).map(p=>[p.id,p]));
    expanded.commentEvidence=new Map();
    for(const post of expanded.snapshot.items){
      const parent=parents.get(post.id);
      if(parent && (post===parent || JSON.stringify(post)===JSON.stringify(parent)))
        expanded.commentEvidence.set(post.id,prior.commentEvidence.get(post.id));
    }
  }
  expanded.snapshot.requiredHead={last:before.liveSequence,sha:before.live_sha256};
  expanded.warning='Часткова довідка за перевіреними сторінками архіву. Очікуємо звірки з новішою стрічкою.';
  return expanded;
}

// Shared Drive reads may continue serving the workspace after this report stops waiting.
function waitForReport(promise,ms,signal) {
  let timer,abort;
  const stop=new Promise((_,reject)=>{
    timer=setTimeout(()=>reject(new DOMException('Час очікування даних вичерпано.','TimeoutError')),ms);
    abort=()=>reject(signal.reason);
    if(signal?.aborted)abort();else signal?.addEventListener('abort',abort,{once:true});
  });
  return Promise.race([promise,stop]).finally(()=>{
    clearTimeout(timer);
    signal?.removeEventListener('abort',abort);
  });
}

// Sequence and digest are attached by the authenticated journal reader.
// A bounded feed is never a substitute for a complete, verified archive.
function position(snapshot){
  return snapshot?.liveSequence||snapshot?.live_checkpoint?.last||0;
}
function digest(snapshot){
  return snapshot?.live_sha256||snapshot?.live_checkpoint?.sha;
}
function covers(previous,next){
  const last=previous?.requiredHead?.last??position(previous);
  const sha=previous?.requiredHead?.sha??digest(previous);
  return !last || position(next)>last ||
    (position(next)===last && (!sha || sha===digest(next)));
}
function previewRows(full,workspace,compact,recent,session,hot,tail){
  // Pick one base. A failed replay may have returned the compact archive,
  // while the workspace still holds a newer verified journal overlay.
  const base=[full,workspace,compact].filter(Boolean).reduce((prior,row)=>
    !prior||position(row)>position(prior)?row:prior,null);
  const projections=session?.projections||[];
  const candidates=[recent,session,hot,tail,...projections].filter(feed=>feed?.head?.sha);
  const checkpoint=digest(base)?{last:position(base),sha:digest(base)}:null;
  const head=candidates.reduce((prior,feed)=>!prior||feed.head.last>prior.last?feed.head:prior,checkpoint);
  const matches=feed=>feed&&(head?feed.head?.sha===head.sha&&feed.head.last===head.last:!feed.head);
  const rows=[...(base?.items||[])];
  // Keep the original records intact for TypeSafe verification. Compare
  // whole rows and aliases, never add counts from overlapping indexes.
  for(const feed of [...projections,session,hot,recent]){
    if(!matches(feed))continue;
    for(const row of feed.items||[])rows.push(row);
    for(const group of feed.byPlatform?.values()||[])for(const row of group)rows.push(row);
  }
  if(matches(tail))for(const {row} of tail.entries)rows.push(row);
  return {items:uniqueArchivePosts(rows),packages:[],partial:true,live_sha256:head?.sha,liveSequence:head?.last};
}

// If the fresh score read failed, Analytics may already have verified the
// same publication. Only recheck missing rows in the frozen daily window.
// The projection's excerpts and its aggregate totals never enter the report.
async function recoverDailyScores(snapshot,partial,analytics,checksum,now,signal){
  if(!analytics || !checksum || snapshot.partial || snapshot.live_degraded || snapshot.projection)return partial;
  const view=analytics(), scores=view?.scores;
  if(!view?.snapshot.projection || view.stale || view.loading || view.scoreError || scores?.incomplete ||
      !scores?.snapshot_sha256 || scores.snapshot_sha256!==view.snapshot.snapshot_sha256 ||
      !covers(view.snapshot,snapshot))return partial;
  signal?.throwIfAborted();
  const present=partial?.assessments||{}, recent=reportWindow(snapshot,now);
  const items=recent.items.filter(row=>!Object.hasOwn(present,row.id) && assessment(scores,row.id));
  if(!items.length)return partial;
  // A window has no archive digest. Require the SHA-256 of every complete
  // row even if the two readers happen to share the same compact base.
  const checked=await analysisForArchive(scores,{items},checksum).catch(error=>{
    if([401,403].includes(error?.status) || error?.name==='AbortError')throw error;
    return null;
  });
  signal?.throwIfAborted();
  if(!checked || analytics()!==view || view.scores!==scores || view.stale || view.loading || view.scoreError ||
      !Object.keys(checked.assessments).length)return partial;
  const analysis={...checked,snapshot_sha256:snapshot.snapshot_sha256};
  const merged=recoverArchiveScores(snapshot,{snapshot,analysis},partial);
  // A later receipt outside the window must not block an in-period update.
  let updated_at=null,latest=-Infinity;
  for(const {id} of recent.items){
    if(!assessment(merged,id))continue;
    const stamp=merged.assessments[id].updated_at, at=Date.parse(stamp);
    if(at>latest){latest=at;updated_at=stamp;}
  }
  return {...merged,updated_at,incomplete:true};
}

// Reuse data from the signed-in workspace. Its regular refresh owns the full archive.
export function workspaceReportInputs(drive, onUnauthorized, recentForSession, analytics) {
  const readInputs=async (current = () => ({}), refreshScores = false, onPreview, signal, now) => {
    const fromWorkspace = () => {
      const {snapshot, analysis} = current() || {};
      return snapshot?.items?.length || snapshot?.snapshot_sha256 ? {snapshot, analysis} : null;
    };
    const fromFeed = feed => feed?.items?.length ? {
      snapshot:{items:feed.items, packages:[], live_sha256:feed.head?.sha || null, partial:true},
      analysis:null,
    } : null;
    const withScores=async inputs=>{
      // Score evidence may add exact verified rows to this report's partial
      // preview. Keep shared workspace/feed arrays unchanged.
      if(inputs.snapshot.partial)inputs={...inputs,snapshot:{...inputs.snapshot,items:[...inputs.snapshot.items]}};
      const reads=new AbortController();
      const active=signal?AbortSignal.any([signal,reads.signal]):reads.signal;
      let verified=null;
      try {
        const fresh=await waitForReport(drive.readAnalysis(inputs.snapshot,{
          signal:active,onVerified:value=>{verified=value;}
        }),30000,active);
        if(!fresh?.incomplete)return {...inputs,analysis:fresh};
        verified=fresh;
      } catch(error) {
        signal?.throwIfAborted();
        if ([401,403].includes(error.status) || error.name==='AbortError')throw error;
      }finally{reads.abort();}
      verified=recoverArchiveScores(inputs.snapshot,fromWorkspace(),verified);
      const analysis=await recoverDailyScores(inputs.snapshot,verified,analytics,drive.checksum,now,signal);
      return {...inputs,analysis,warning:analysis?'Завантажено частину перевірених оцінок.':'Оцінки недоступні.'};
    };
    try {
      if(refreshScores){
        const optional=async read=>{
          try {return await waitForReport(read(),10000,signal);}
          catch(error){signal?.throwIfAborted();if([401,403].includes(error.status))throw error;return null;}
        };
        let feedPromise,previewPromise,finished=false;
        const partialInputs=async(full,readError)=>{
          feedPromise??=Promise.all([
            optional(()=>drive.readRecentFeed?.()),optional(()=>recentForSession?.()),
            optional(()=>drive.readHotFeed?.()),optional(()=>drive.readRecentTail?.()),
            optional(()=>drive.readVerifiedBase?.()),
          ]);
          const [recent,session,hot,tail,compact]=await feedPromise;
          if(!current())throw new Error('Сеанс завершено.');
          const snapshot=previewRows(full,fromWorkspace()?.snapshot,compact,recent,session,hot,tail);
          // Owner-verified receipts can carry the exact archived publication
          // even if the compact index and both feed projections are offline.
          const result=await withScores({snapshot,analysis:null});
          if(!result.snapshot.items.length)throw readError || new Error('Не вдалося завантажити архів для довідки.');
          return result;
        };
        // Render an interim draft during a slow replay. Only the verified
        // archive can produce a complete draft. A fast read skips the preview.
        const timer=onPreview && setTimeout(async()=>{
          try{
            const preview=await (previewPromise=partialInputs());
            if(!finished && current())await onPreview(preview);
          }catch(error){
            if(!finished && current() && [401,403].includes(error.status))onUnauthorized(error);
          }
        },1200);
        try{
          // A transient Drive failure can resolve to a verified but degraded snapshot.
          // Retry that read once, reusing the Drive reader's checksum-verified page cache.
          const replay=(async()=>{
            let first;
            try{first=await drive.readArchive();}
            catch(error){
              if(![408,429,500,502,503,504].includes(error.status))throw error;
              if(!current() || signal?.aborted)throw error;
              return drive.readArchive();
            }
            if(!/^(?:head_lookup|head_read|page_read)_http_(?:408|429|500|502|503|504)$/.test(first?.live_degraded))return first;
            if(!current() || signal?.aborted)return first;
            return drive.readArchive();
          })();
          const scoredFull=async snapshot=>{
            const cached=fromWorkspace(),active=cached?.snapshot;
            // An in-flight read may have started before a workspace refresh.
            // Never transfer assessments between revisions or compact bases.
            if(active?.liveSequence&&active.live_sha256&&!active.partial&&!active.live_degraded&&
               active.snapshot_sha256&&active.snapshot_sha256===snapshot.snapshot_sha256&&position(active)>position(snapshot))
              snapshot=active;
            return withScores({snapshot,analysis:active===snapshot?cached.analysis:null});
          };
          let full,readError;
          try{full=await waitForReport(replay,45000,signal);}
          catch(error){signal?.throwIfAborted();if([401,403].includes(error.status))throw error;readError=error;}
          if(!current())throw new Error('Сеанс завершено.');
          if(full && !full.live_degraded && !full.partial)return await scoredFull(full);
          if(readError?.name==='TimeoutError'){
            // Keep the exact in-flight replay. A retry or an edit invalidates its recipient.
            const completeArchive=async()=>{
              const snapshot=await replay;
              if(!current() || signal?.aborted)return null;
              return snapshot && !snapshot.live_degraded && !snapshot.partial ? scoredFull(snapshot) : null;
            };
            let partial;
            try{partial=await (previewPromise || partialInputs(null,readError));}
            catch(error){
              signal?.throwIfAborted();
              if([401,403].includes(error.status))throw error;
              partial={snapshot:{items:[],partial:true},analysis:null};
            }
            return {...partial,completeArchive,warning:['Часткова довідка. Повний архів продовжує завантажуватися.',partial.warning].filter(Boolean).join(' ')};
          }
          const partial=await partialInputs(full,readError);
          return {...partial,warning:['Повний архів недоступний. Довідку сформовано за частиною публікацій.',partial.warning].filter(Boolean).join(' ')};
        }finally{finished=true;clearTimeout(timer);}

      }
      const loaded = fromWorkspace();
      if (loaded) return loaded;
      if (recentForSession) {
        let feed = await recentForSession();
        if (!feed?.items?.length && current()) {
          try {feed = await drive.readRecentFeed();}
          catch (error) {if ([401,403].includes(error.status)) throw error;}
        }
        const recent = fromWorkspace() || fromFeed(feed);
        if (recent) return recent;
      }
      const snapshot = await drive.readArchive();
      return await withScores({snapshot,analysis:null});
    } catch (error) {
      if ([401,403].includes(error.status)) {
        if (current()) onUnauthorized(error);
        throw error;
      }
      const loaded = fromWorkspace();
      if (!refreshScores && loaded) return loaded;
      throw error;
    }
  };
  return async (current, refreshScores, onPreview, signal, now=new Date())=>{
    const inputs=await readInputs(current,refreshScores,onPreview,signal,now);
    if(!refreshScores || !drive.readCommentsCatalog || !drive.readCommentsPage)return inputs;
    const withComments=async source=>{
      const evidence=new Map(), reads=new AbortController();
      const active=signal?AbortSignal.any([signal,reads.signal]):reads.signal;
      let complete=false;
      try {
        complete=await waitForReport(readReportComments(drive,source.snapshot.items,now,active,evidence,PERIODS.daily),12000,active);
      }catch(error){
        signal?.throwIfAborted();
        if([401,403].includes(error.status)){
          if(current?.())onUnauthorized(error);
          throw error;
        }
      }finally{reads.abort();}
      const result={...source,commentEvidence:evidence};
      if(!complete)result.warning=[source.warning,
        'Не вдалося прочитати весь архів коментарів за добу. Враховано доступні лічильники й перевірені коментарі.'].filter(Boolean).join(' ');
      return result;
    };
    const result=await withComments(inputs);
    if(inputs.completeArchive)result.completeArchive=async()=>{
      const full=await inputs.completeArchive();
      return full ? withComments(full) : null;
    };
    return result;
  };
}

export function createReportsController(loadInputs, reportSources = () => []) {
  let snapshot=null, analysis=null, session=0, mountedTitle, generated=null;
  let completeInput=null, resumeFromWorkspace=null, growPreview=null, draft=null, cutoffValue='';
  // A Drive replay belongs to the signed-in session, not to the route that
  // started it. Only the currently mounted view may display its result.
  let view=null, editRevision=0, generationRequest=null, latestGeneration=null;
  const staleScores=candidate=>{
    const prior=Date.parse(generated.inputs.analysis?.updated_at),next=Date.parse(candidate.analysis?.updated_at);
    return Number.isFinite(prior) && Number.isFinite(next) && next<prior;
  };
  const freshScores=candidate=>{
    if(!candidate.analysis || staleScores(candidate))return false;
    return reportScoreRevision(generated.recent,candidate.analysis)!==generated.scoreRevision;
  };
  const refreshInputs=(ready,cutoff)=>{
    // A historical period does not make a pre-click archive fresh enough
    // to promote a partial read to a complete, approvable document.
    if(!ready)return null;
    const prior=generated.inputs, next=ready.snapshot, before=prior.snapshot;
    // On the very same complete archive a new score can arrive after
    // generation even when the last archive read preceded the click.
    if(next!==before && ready.completeAt<Date.parse(generated.report.generated_at))return null;
    if(next===before && ready.analysis===prior.analysis)return null;
    if(!covers(before,next))return null;
    if(before.partial || before.live_degraded)return ready;
    // A workspace update can publish a partly read catalogue before its
    // remaining scores arrive. Keep ratings on this exact snapshot only.
    if(ready.analysis?.incomplete && next===before)
      ready={...ready,analysis:recoverArchiveScores(next,prior,ready.analysis)};
    if(next!==before){
      if(!generated.changes.has(next))
        generated.changes.set(next,changedWindow(generated.recent.items,reportWindow(next,cutoff,true).items));
      if(generated.changes.get(next))return ready; // Use ratings verified for this snapshot only.
    }
    return freshScores(ready)?ready:null;
  };
  return {
    update(s,a,{completeAt=0}={}) {
      snapshot=s;analysis=a;
      completeInput=Number.isFinite(completeAt) && completeAt>0 && s && !s.partial && !s.live_degraded
        ? {snapshot:s,analysis:a,completeAt} : null;
      if(mountedTitle?.isConnected && (completeInput || generated))resumeFromWorkspace?.();
    },
    isMounted() {return !!mountedTitle?.isConnected;},
    progress(load){
      view?.progress(load);
      if(load?.preview && mountedTitle?.isConnected)growPreview?.(load);
    },
    clear() {
      session++;latestGeneration?.abort();latestGeneration=generationRequest=view=null;editRevision=0;
      snapshot=null;analysis=null;generated=null;mountedTitle=null;completeInput=null;resumeFromWorkspace=null;growPreview=null;draft=null;cutoffValue='';
    },
    mount(main) {
      const current=session;
      const el=(tag,cls,value)=>{const e=document.createElement(tag);e.className=cls||'';if(value!=null)e.textContent=value;return e;};
      const title=el('h1','page-header__title','Аналітична довідка');main.append(title);mountedTitle=title;
      if(!snapshot) {main.append(el('p','empty-state','Увійдіть, щоб відкрити архів.'));return;}
      const grid=el('div','reports-one-click'), card=el('div','report-generation-actions');
      const preview=el('div','section-card'), header=el('div','report-preview-header'), tools=el('div','report-preview-header__toolbar');
      header.append(el('div','report-preview-header__title','Попередній перегляд довідки'),tools);preview.append(header);
      const notice=el('p','report-summary-box');
      notice.setAttribute('role','status');preview.append(notice);
      // Reuse the workspace's verification counts. Journal changes do not
      // represent the number of publications in the daily report.
      const tracker=el('div','report-archive-progress'), details=el('small'), bar=el('progress');
      tracker.hidden=true;tracker.style.cssText='display:grid;gap:6px;padding:10px 12px';
      bar.style.cssText='width:100%;height:8px;accent-color:#176ac3';
      tracker.append(el('strong','','Перевірка архіву'),details,bar);preview.append(tracker);
      const frame=el('iframe','report-preview-frame');frame.title='Попередній перегляд довідки';frame.style.cssText='width:100%;border:0';frame.hidden=true;
      frame.setAttribute('sandbox','allow-same-origin allow-modals');preview.append(frame);
      grid.append(card,preview);main.append(grid);
      const button=(parent,label,fn)=>{const b=el('button','report-toolbar-btn',label);b.onclick=fn;parent.append(b);return b;};
      card.style.cssText='flex-wrap:wrap;align-items:center;gap:10px';
      const period=el('label','report-period','Кінець періоду (Київ) · без дати — останні 24 години');
      period.style.cssText='display:flex;align-items:center;flex-wrap:wrap;gap:8px;font-size:14px;min-width:0';
      const cutoff=el('input','form-input');
      cutoff.type='datetime-local';cutoff.step='1';cutoff.value=cutoffValue;
      cutoff.style.cssText='width:auto;max-width:100%;min-width:0;min-height:44px;box-sizing:border-box';
      period.append(cutoff);card.append(period);
      const reset=button(card,'Останні 24 години',()=>{
        cutoff.value=cutoffValue='';reset.hidden=true;
      });
      reset.hidden=!cutoffValue;
      cutoff.oninput=()=>{cutoffValue=cutoff.value;reset.hidden=!cutoffValue&&!cutoff.validity.badInput;};
      let active=null, editable=false, ready=false, request=0, previewSize;
      let userDraft=false;
      const capture=()=>{
        if(userDraft && ready && active)
          draft={html:frame.contentDocument.documentElement.outerHTML,status:active.status,edited:active.edited,approvedAt:active.approvedAt};
      };
      const hasPreview=()=>ready && !!active && (active.manual || active.report.statistics.posts>0);
      const canExport=()=>hasPreview() && (!active.manual || active.edited);
      const partial=()=>active?.report.coverage==='partial';
      const partialLabel='Часткова довідка. Враховано лише завантажені публікації.';
      const exportNotice=()=>partial()?'Часткову довідку затверджено. Розпочато завантаження JSON.':
        'Довідку затверджено. Розпочато завантаження JSON.';
      const updateActions=()=>{
        print.disabled=!hasPreview();
        approve.disabled=!canExport();
      };
      const editState=()=>{
        edit.disabled=!ready;
        edit.textContent=editable?'Завершити редагування':'Редагувати';
        edit.setAttribute('aria-pressed',String(editable));
        for(const field of frame.contentDocument?.querySelectorAll('[data-report-field]')||[])field.contentEditable=editable?'plaintext-only':'false';
      };
      const begin=()=>{
        capture();request++;active=null;ready=false;editable=false;
        edit.disabled=approve.disabled=print.disabled=true;edit.textContent='Редагувати';edit.setAttribute('aria-pressed','false');
        previewSize?.disconnect(); frame.style.removeProperty('height');
        frame.hidden=true;return request;
      };
      const loadTemplate=async()=>{
        const response=await fetch(new URL('./report-templates/daily.html',import.meta.url),{credentials:'omit'});
        if(!response.ok)throw new Error('Шаблон недоступний. Оновіть сторінку та спробуйте ще раз.');
        return new DOMParser().parseFromString(await response.text(),'text/html');
      };
      const show=(doc,seq)=>{
        // Mark each field once. Reopening a draft keeps its saved DOM.
        // Stable addresses let a heading, table cell or mixed-text row retain
        // its edits without making the row's markup itself editable.
        if(!doc.documentElement.hasAttribute('data-editor-fields')) {
          [...doc.body.querySelectorAll('*')].forEach((el,index)=>{
            if(el.closest('script,style,svg,template,.tone-plots'))return;
            if(partial() && el.matches('.period,.edition'))return;
            if(!el.children.length) {
              if(el.textContent.trim() || el.matches('td,th,[data-report-field]'))
                el.dataset.reportField='field-'+index;
              return;
            }
            [...el.childNodes].forEach((node,i)=>{
              if(node.nodeType!==3 || !node.textContent.trim())return;
              const field=doc.createElement('span');field.dataset.reportField='text-'+index+'-'+i;
              if(el.hasAttribute('data-review'))field.dataset.review=el.dataset.review;
              node.replaceWith(field);field.append(node);
            });
            if(el.querySelector(':scope > [data-report-field]'))el.removeAttribute('data-review');
          });
          doc.documentElement.dataset.editorFields='true';
        }
        doc.documentElement.dataset.previewRequest=String(seq);
        if(!doc.getElementById('report-edit-style')) {
          const style=doc.createElement('style');style.id='report-edit-style';
          style.textContent='[contenteditable="plaintext-only"]{outline:1px dashed #687e99;cursor:text;min-width:1ch}[contenteditable="plaintext-only"]:focus{outline:2px solid #175cd3;background:#fff;color:#172b4d}';
          // The screen footer is hidden on paper. Keep coverage on every printed page.
          if(partial())style.textContent+='@page { @bottom-left { content:"ARGUS   /   Часткова довідка" } }';
          doc.head.append(style);
        }
        frame.srcdoc=doc.documentElement.outerHTML;frame.hidden=false;
      };
      frame.onload=()=>{
        const doc=frame.contentDocument;
        if(current!==session || !title.isConnected || doc?.documentElement?.dataset.previewRequest!==String(request))return;
        previewSize?.disconnect();
        const resize=()=>{
          if(!frame.isConnected||doc!==frame.contentDocument){previewSize?.disconnect();return;}
          const view=doc.defaultView;
          if(!view?.matchMedia('(max-width: 800px)').matches){frame.style.removeProperty('height');return;}
          const height=Math.ceil(doc.body.getBoundingClientRect().height)+12;
          const value=Math.max(280,Math.min(100000,height))+'px';
          if(frame.style.height!==value)frame.style.height=value;
        };
        if(typeof ResizeObserver==='function'){previewSize=new ResizeObserver(resize);previewSize.observe(doc.body);}
        resize();
        ready=!!active;editState();updateActions();approve.textContent=active?.status==='approved'?'Завантажити затверджену довідку':'Затвердити та завантажити';
        doc.addEventListener('input',event=>{
          const field=event.target;
          if(!editable || !field.dataset.reportField)return;
          field.dataset.review=String(!field.textContent.trim()||field.textContent.trim()===REVIEW);
          if(active){editRevision++;active.edited=true;updateActions();capture();}
        });
      };
      const generate=async()=>{
        if(generationRequest){
          generationRequest.abort(new Error('Генерацію скасовано.'));
          return;
        }
        let now;
        const requestedAt=new Date();
        try{
          if(!cutoff.reportValidity())return;
          now=kyivReportCutoff(cutoff.value,requestedAt);
        }catch(error){notice.textContent=error.message;return;}
        const controller=new AbortController();
        latestGeneration?.abort();
        growPreview=null;
        latestGeneration=generationRequest=controller;
        view.busy(true);
        const revision=editRevision,initialComplete=completeInput;
        const generatedAt=requestedAt.toISOString();
        const valid=()=>!controller.signal.aborted && current===session && editRevision===revision;
        const getCurrent=()=>valid()?{snapshot,analysis}:null;
        notice.textContent='Завантаження…';
        let finalized=false, completedFromWorkspace=false;
        try {
          const template=waitForReport(loadTemplate(),15000,controller.signal);
          const present=(dailyDoc,inputs,interim,fromWorkspace=false)=>{
            if(!valid() || (interim && finalized && !fromWorkspace))return;
            if(!fromWorkspace && generated?.report.generated_at===generatedAt &&
                !covers(generated.inputs.snapshot,inputs.snapshot)){
              // The preview can already contain newer publications than the
              // original archive request. Never regress to an older/forked head.
              if(!interim && !completedFromWorkspace){
                generated.interim=false;
                generated.inputs.warning='Часткова довідка. Очікуємо на оновлення архіву до версії стрічки.';
                view.message(generated.inputs.warning);
                resumeFromWorkspace?.();
              }
              return;
            }
            if(completedFromWorkspace && !fromWorkspace){
              // The workspace can finish replay before this read finishes
              // checking scores and comments. Only enrich that exact archive.
              if(interim || inputs.snapshot!==generated.inputs.snapshot || inputs.snapshot.partial || inputs.snapshot.live_degraded)return;
              const previous=generated.inputs;
              const newer=freshScores(inputs);
              if(!newer && !inputs.commentEvidence?.size)return;
              inputs={...previous,analysis:newer?inputs.analysis:previous.analysis,
                commentEvidence:new Map([...(previous.commentEvidence || []),...(inputs.commentEvidence || [])])};
            }
            const sources=reportSources(), recent=reportWindow(inputs.snapshot,now,true);
            if(interim)recent.partial=true;
            const selection={period:PERIODS.daily,platform:'all',region:'all',dsns:false};
            const report=archiveReport(recent,inputs.analysis,selection,now,sources,inputs.commentEvidence);
            // The generation timestamp is independent of a historical cutoff.
            report.generated_at=generatedAt;
            const doc=report.statistics.posts?fillReport(dailyDoc.cloneNode(true),'daily',report,recent,inputs.analysis):null;
            draft=null;
            generated={inputs,recent,changes:new WeakMap(),report,doc,interim,scoreRevision:reportScoreRevision(recent,inputs.analysis),
              sourceRevision:reportSourceRevision(sources)};
            view.render();
            if(!fromWorkspace && (inputs.snapshot.partial || inputs.snapshot.live_degraded ||
                (completeInput && completeInput!==initialComplete && completeInput.snapshot!==inputs.snapshot)))resumeFromWorkspace?.();
          };
          // A timed-out replay can fail before the workspace's next refresh
          // succeeds. Upgrade this untouched draft from that verified result,
          // keeping its original 24-hour window.
          resumeFromWorkspace=()=>{
            const ready=completeInput;
            if(!valid() || !mountedTitle?.isConnected || !generated || generated.report.generated_at!==generatedAt)return;
            const prior=generated;
            const upgrade=refreshInputs(ready,now);
            if(!upgrade && prior.sourceRevision===reportSourceRevision(reportSources()))return;
            void template.then(doc=>{
              if(!valid() || ready!==completeInput || generated!==prior)return;
              if(!upgrade){
                // Registry-only refresh: keep even a partial draft's original
                // cutoff, scores and comments, and let the full read finish.
                present(doc,prior.inputs,prior.interim,true);
                return;
              }
              completedFromWorkspace=true;
              present(doc,{...upgrade,commentEvidence:generated.inputs.commentEvidence},false,true);
            }).catch(error=>{if(valid() && generated===prior)view.message(error.message);});
          };
          const preview=async inputs=>present(await template,inputs,true);
          const [doc,inputs]=await Promise.all([template,
            loadInputs?waitForReport(loadInputs(getCurrent,true,preview,controller.signal,now),100000,controller.signal):getCurrent()]);
          finalized=true;
          if(valid()){
            present(doc,inputs,false);
            if(inputs?.completeArchive){
              // A complete, edited or approved version always wins. Expand
              // an untouched draft at geometric intervals, not on every tick.
              let next=1;
              growPreview=load=>{
                if(!valid() || completedFromWorkspace || draft || !generated?.inputs.snapshot.partial ||
                   generated.report.generated_at!==generatedAt || load.verified<next || load.verified>=load.total)return;
                next=Math.max(2000,load.verified*2);
                try{
                  const expanded=progressWindow(inputs,load.preview,now,generated.report.statistics.posts,generated.inputs.snapshot);
                  if(!expanded || !changedWindow(generated.recent.items,expanded.snapshot.items))return;
                  present(doc,expanded,false,true);
                }catch{
                  // A preview must never interrupt the shared archive read.
                  growPreview=null;
                }
              };
              const failed=error=>{
                if(!valid() || completedFromWorkspace)return;
                generated.inputs.warning=error?.message || 'Повний архів недоступний. Показано часткову довідку.';
                view.message(generated.inputs.warning);
              };
              inputs.completeArchive().then(full=>{
                if(!valid())return;
                growPreview=null;
                if(full)present(doc,full,false);else failed();
              }).catch(failed);
            }
          }
          else if(current===session && editRevision!==revision && draft?.status!=='approved'){
            if(generated)generated.interim=false;
            view.message('Збережено відредаговану чернетку.');
          }
        }catch(e){if(current===session && !completedFromWorkspace && editRevision===revision){
          if(generated){generated.interim=false;generated.inputs={...generated.inputs,warning:e.message};}
          view.message(e.message);
        }} finally {
          finalized=true;
          if(generationRequest===controller){generationRequest=null;view.busy(false);}
        }
      };
      const showGenerated=(seq=begin())=>{
        approve.textContent='Затвердити та завантажити';
        const {inputs,report,doc}=generated;
        const digest=inputs.snapshot.snapshot_sha256 || inputs.analysis?.snapshot_sha256 || null;
        active={report,snapshot:inputs.snapshot,digest,status:draft?.status||'draft',approvedAt:draft?.approvedAt};
        userDraft=!!draft;
        if(!report.statistics.posts){
          notice.textContent=generated.interim?'Часткова довідка. Завантажуємо повний архів…':
            (inputs.snapshot.partial || inputs.snapshot.live_degraded)?
              (inputs.warning || 'Повний архів недоступний. У завантаженій частині за цей період публікацій немає.'):
              'За обрані 24 години в архіві немає публікацій. Виберіть інший час або оновіть архів.';
          const discoveries=report.statistics.undated_discoveries?.posts;
          if(discoveries)notice.textContent+=' За добу виявлено матеріалів без дати публікації — '+discoveries.toLocaleString('uk-UA')+'. До підсумку опублікованих за добу їх не включено.';
          return;
        }
        const html=draft?.html||doc.documentElement.outerHTML;
        show(new DOMParser().parseFromString(html,'text/html'),seq);
        notice.textContent=generated.interim?'Часткова довідка. Завантажуємо повний архів…':inputs.warning||(inputs.analysis?.incomplete?'Завантажено частину перевірених оцінок.':'');
        if(partial()){
          if(draft)notice.textContent=partialLabel;
          notice.textContent+=(notice.textContent?' ':'')+(active.status==='approved'?
            'Цю версію затверджено. Щоб оновити дані, згенеруйте довідку знову.':
            'Друк доступний. Затвердження часткової довідки потребує підтвердження.');
        }
      };
      const openDaily=()=>{
        if(generated){showGenerated();return;}
        const seq=begin();
        const currentForm=()=>session===current && title.isConnected && seq===request && !generated;
        loadTemplate().then(doc=>{
          if(!currentForm())return;
          active={manual:true,edited:!!draft?.edited,status:draft?.status||'draft',approvedAt:draft?.approvedAt,snapshot:{items:[]},digest:null,
            report:{template:'daily',origin:'manual',evidence:{}}};
          userDraft=!!draft;
          show(draft?new DOMParser().parseFromString(draft.html,'text/html'):cleanTemplate(doc,'daily'),seq);
        }).catch(error=>{
          if(currentForm() && !notice.textContent)notice.textContent=error.message;
        });
      };
      const generateButton=button(card,'Згенерувати довідку',()=>generate());
      const edit=button(tools,'Редагувати',()=>{
        if(!ready || !active)return;
        if(active.status==='approved'){
          active.status='draft';active.approvedAt=null;approve.textContent='Затвердити та завантажити';
          notice.textContent=partial()?partialLabel:'';
        }
        editRevision++;userDraft=true;editable=!editable;editState();capture();
      });
      const print=button(tools,'Друк',()=>{
        if(!hasPreview())return;
        try{frame.contentWindow.print();}
        catch{notice.textContent='Не вдалося відкрити вікно друку. Спробуйте ще раз.';}
      });
      const download=approvedAt=>{
        const doc=frame.contentDocument;
        const sourceIds=new Set([...(active.report.daily?.statements||[]),
          ...Object.values(active.report.platform_metrics||{}).map(row=>row.last_post_id).filter(Boolean),
          ...(active.report.daily?.speakers||[]).flatMap(s=>s.ids).filter(id=>!String(id).startsWith('citation:')),
          ...(active.report.daily?.events||[]).map(e=>e.id),
          ...(active.report.daily?.references||[]).map(r=>r.archiveId).filter(Boolean),
          ...Object.values(active.report.evidence).flat(),
          ...(active.report.topics||[]).map(t=>t.post_id),
          ...(active.report.daily_topics||[]).map(t=>t.post_id),
          ...(active.report.statistics?.mention_coverage?.media_examples||[]),
          ...(active.report.speakers||[]).flatMap(s=>s.ids),
          ...Object.values(active.report.narratives||{}).flat().map(t=>t.post_id),
          ...(active.report.recent||[])]);
        const artifact={format:'argus-reviewed-report-v1',status:'approved',approved_at:approvedAt,
          ...(partial()?{coverage:'partial',coverage_note:partialLabel}:{}),
          snapshot_sha256:active.digest,report:active.report,html:doc.documentElement.outerHTML,
          sources:(generated?.recent.items || []).filter(p=>sourceIds.has(p.id))
            .map(p=>({id:p.id,url:safeUrl(p.url),published_at:p.published_at || p.publishedAt,
              text:[p.text,p.content,p.title].find(value=>typeof value==='string'&&value.trim())})),
          unresolved_fields:[...doc.querySelectorAll('[data-review="true"]')].filter(e=>!e.closest('[hidden]') && e.getClientRects().length).map(e=>e.dataset.reportField||e.className)};
        const url=URL.createObjectURL(new Blob([JSON.stringify(artifact,null,2)],{type:'application/json'}));
        const a=el('a');a.href=url;
        a.download=partial()?'argus-report-reviewed-partial.json':'argus-report-reviewed.json';
        a.hidden=true;document.body.append(a);
        try{a.click();}finally{a.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);}
      };
      const approve=button(tools,'Затвердити та завантажити',()=>{
        if(!canExport())return;
        if(partial() && active.status!=='approved' && !window.confirm(
          partialLabel+' Після завантаження повного архіву показники можуть змінитися.\n\n'+
          'Затвердити поточну версію та завантажити JSON з позначкою «Часткова довідка»?'))return;
        const wasEditing=editable, approvedAt=active.approvedAt || new Date().toISOString();
        editable=false;editState();
        try{download(approvedAt);}
        catch{
          editable=wasEditing;editState();
          notice.textContent='Не вдалося завантажити файл. Спробуйте ще раз.';
          return;
        }
        // Freeze the displayed version only after dispatching the download.
        // Shared archive reads may continue, but cannot replace a reviewed copy.
        editRevision++;userDraft=true;active.status='approved';active.approvedAt=approvedAt;capture();
        generationRequest?.abort();
        notice.textContent=exportNotice();
        approve.textContent='Завантажити затверджену довідку';
      });
      edit.disabled=approve.disabled=print.disabled=true;
      view={
        render(){
          if(!title.isConnected)return;
          userDraft=false;
          showGenerated();
        },
        message(text){if(title.isConnected)notice.textContent=text;},
        progress(load){
          tracker.hidden=!(load?.initial || load?.total>0);
          if(!tracker.hidden)syncArchiveProgress(details,bar,load,false,'Перебіг перевірки архіву');
        },
        busy(running){
          cutoff.disabled=reset.disabled=running;
          generateButton.textContent=running?'Скасувати генерацію':'Згенерувати довідку';
        }
      };
      view.busy(!!generationRequest);
      openDaily();
      if(generationRequest && !generated)notice.textContent='Завантаження…';
      if(generated && !draft)resumeFromWorkspace?.();
    }
  };
}
