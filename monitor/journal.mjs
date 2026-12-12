import {captureLabel,fileId,isYandexNewsroom,validateSnapshot} from './catalog.mjs';

// Keep the newest metadata, but don't let a card overwrite its matching body.
// Some original records (e.g. Telegram) have no explicit completeness flag.
// Never upgrade them on length alone, or join text across edits or aliases.
export function retainText(newer,older) {
  if(!older?.text || newer.text_may_be_truncated!==true ||
     !newer.id || newer.id!==older.id || !newer.platform || newer.platform!==older.platform ||
     newer.sample || older.sample || captureLabel(newer) || captureLabel(older) ||
     older.capture_mode==='public_article_excerpt' ||
     (older.text_may_be_truncated!=null && older.text_may_be_truncated!==false))return newer;
  const prefix=(newer.text||'').trimEnd().replace(/(?:…|\.{3})$/u,'').trimEnd();
  if(!prefix){
    if(newer.text || older.text_may_be_truncated!==false)return newer;
  }else{
    if(!older.text.startsWith(prefix))return newer;
    if(older.text_may_be_truncated!==false && older.text.length<=prefix.length)return newer;
  }
  return {...newer,text:older.text,text_may_be_truncated:older.text_may_be_truncated};
}

function mergeRows(newer,older,id) {
  const row=retainText(newer,older);
  const merged={...older,...row,id};
  // A previous excerpt's flags do not describe a later, newly collected body.
  if(older?.text_may_be_truncated===true && !('text_may_be_truncated' in row))delete merged.text_may_be_truncated;
  if(older?.capture_mode==='search_preview' && !('capture_mode' in row))delete merged.capture_mode;
  if(older?.processing_status==='metadata_only' && !('processing_status' in row))delete merged.processing_status;
  return merged;
}

// Keep references, not copies, to the newest checked revisions. Limit each
// origin separately so a busy public account cannot crowd out official records.
// Reading a filter must not require scanning all the checked pages again.
function platformPreview() {
  const platforms=new Map();
  function eligible(row) {
    if(!['facebook','instagram','vk','x','yandex'].includes(row.platform)||
       !['general','dsns','unknown'].includes(row.origin)||row.sample||
       row.capture_mode==='search_preview'||row.source_match==='search_query_only'||
       row.published_at_is_estimated||row.published_at_precision==='estimated'||isYandexNewsroom(row))return false;
    const time=Date.parse(row.published_at||row.discovered_at);
    return Number.isFinite(time)&&time<=Date.now();
  }
  function add(entry){
    const row=entry.row;
    if(!eligible(row))return;
    if(!platforms.has(row.platform))platforms.set(row.platform,new Map());
    const groups=platforms.get(row.platform);
    if(!groups.has(row.origin))groups.set(row.origin,[]);
    const entries=groups.get(row.origin);
    if(entries.length<150)entries.push(entry);
  }
  return {add,eligible,platforms,rows:platform=>[...(platforms.get(platform)?.values()||[])].flat().map(entry=>entry.row)};
}

// Immutable pages are linked backwards. Advance the local cursor only when every
// page down to the prior committed sequence has passed validation.
export function createJournal() {
  let last=0, digest=null, overlay=new Map(), previousBase, result, latestUpdated;
  let interrupted=null;
  // Reuse a verified LIVE overlay only for the exact verified base it belongs
  // to. Failed or incomplete loads never advance the local checkpoint.
  const verified = (base,reason) => {
    const shown = result && base === previousBase ? result : base;
    return {...shown, live_degraded: reason};
  };
  async function read(base,head,load,onProgress) {
    // Consume once. Invalid data, a changed chain or a different base must
    // discard the staged suffix without ever committing it to the overlay.
    const pending=interrupted;
    interrupted=null;
    // A verified base contains every event through its compacted checkpoint.
    // Never fetch that history again on cold start; keep the immutable chain
    // for clients already reading the prior base during publication.
    const checkpoint=base.live_checkpoint;
    if(checkpoint && checkpoint.last>last) {
      if(!fileId(checkpoint.id) || !/^[a-f0-9]{64}$/.test(checkpoint.sha) || !Number.isSafeInteger(checkpoint.last)) return verified(base,'bad_checkpoint');
      last=checkpoint.last;digest=checkpoint.sha;overlay=new Map();result=null;latestUpdated=base.updated_at;
    }
    if(!head && last) return verified(base,'missing_head');
    if(head && (head.last<last || (head.last===last && head.sha!==digest))) return verified(base,'gap');
    if(head && head.last!==last) {
      const compatible=pending && pending.base===base && pending.last===last && pending.digest===digest;
      const matches=ref=>['id','sha','first','last'].every(key=>pending.head[key]===ref[key]);
      const resume=compatible && matches(head) ? pending : null;
      let prior=compatible && head.last>pending.head.last ? pending : null;
      let latestById=resume?.latestById ?? new Map();
      const selected=resume?.selected??platformPreview();
      let pages=resume?.pages ?? 0, nextUpdated=resume?.nextUpdated;
      let cursor=resume?.cursor ?? head, expected=cursor.last;
      const total=head.last-last;
      // One lookup per in-flight read, including when a linked suffix replaces
      // the map. The reader can consult validated pages without a second replay.
      const lookup=id=>latestById.get(id)?.row;
      // Lazy view of rows that passed both page digest and shape checks. This
      // is not a checkpoint. Only the completed read commits the overlay.
      // The newest page is read first. Restore publication order before
      // resolving aliases with identical observation times in either view.
      const ordered=()=>[...latestById.values()].sort((a,b)=>a.first-b.first);
      // A cold replay may outlive several index refreshes. Allow a report
      // to use the corresponding compact base without importing a newer
      // feed. On incremental replay use the previous verified result.
      const anchor=result && previousBase===base?result:base;
      const preview={last:head.last,sha:head.sha,baseRows:()=>anchor.items,platformRows:selected.rows,
        applyPlatform(platform,items){
          const revisions=selected.rows(platform);
          // Even outside the bounded prefix, a verified move or withdrawal
          // must remove an ID from any older page already on screen.
          const keep=items.filter(item=>{
            const latest=lookup(item.id);
            if(!latest)return true;
            if(latest.platform!==platform||!selected.eligible(latest))return false;
            revisions.push(latest);
            return true;
          });
          return startupPlatformRows(revisions,keep,platform);
        },*rows(){
        for(const {row} of ordered())yield row;
      },*publisherUpdates(){
        // Only the last checked version per ID. The channel view orders its
        // own small subset by publication date, so skip a full archive sort.
        for(const {row} of latestById.values())yield row;
      }};
      const report=(skipped=0)=>onProgress?.({verified:head.last-expected,total,pages,...(skipped?{skipped}:{})},lookup,preview);
      if(Number.isSafeInteger(total)&&total>0)report();
      while(expected>last) {
        if(!cursor || !fileId(cursor.id) || !/^[a-f0-9]{64}$/.test(cursor.sha) ||
           !Number.isSafeInteger(cursor.first) || !Number.isSafeInteger(cursor.last) ||
           cursor.last!==expected || cursor.first<=last || cursor.first>expected) return verified(base,'incomplete');
        // New publications may have arrived during a long read. Only a
        // verified previous pointer matching every field of the old head
        // proves that the staged pages belong to this longer chain.
        if(prior && expected<=prior.head.last){
          if(matches(cursor)){
            // Preserve the newest payload and the earliest insertion order.
            for(const [id,entry] of latestById){
              const older=prior.latestById.get(id);
              if(older){
                entry.first=older.first;
                entry.row=retainText(entry.row,older.row);
              }
              prior.latestById.set(id,entry);
            }
            latestById=prior.latestById;
            // A newer page may have moved a previously visible ID to another
            // platform. Only carry over entries still current in the linked map.
            for(const groups of prior.selected.platforms.values())for(const entries of groups.values())
              for(const entry of entries)if(latestById.get(entry.row.id)===entry)selected.add(entry);
            pages+=prior.pages;
            cursor=prior.cursor;
            const skipped=expected-cursor.last;
            expected=cursor.last;
            prior=null;
            report(skipped);
            continue;
          }
          prior=null;
        }
        let page;
        try {page=await load(cursor);}
        catch(error) {
          const status=error?.status;
          if(status===408 || status===429 || (status>=500 && status<600) || (!status && error?.network===true)){
            // One session-only continuation, using the existing deduplicated
            // rows. The failing page still needs its normal integrity checks.
            if(prior)interrupted=prior;
            else if(pages)interrupted={base,last,digest,head:{...head},cursor:{...cursor},latestById,selected,pages,nextUpdated};
          }
          throw error;
        }
        if(!pages)nextUpdated=page.updated_at;
        validateSnapshot({items:page.items,packages:[]},false);
        if(page.items.length!==cursor.last-cursor.first+1 || page.items.some(p=>typeof p.id!=='string'||!p.id)) return verified(base,'incomplete_page');
        // Walk newest first. Retain one payload per id and its original
        // insertion order for the alias merge, even across page boundaries.
        for(let i=page.items.length-1;i>=0;i--){
          const row=page.items[i], first=cursor.first+i;
          const entry=latestById.get(row.id);
          if(entry){
            entry.first=first;
            entry.row=retainText(entry.row,row);
          }
          else {
            const latest={row,first};
            latestById.set(row.id,latest);
            selected.add(latest);
          }
        }
        pages++;
        expected=cursor.first-1; cursor=page.previous;
        report();
      }
      if((cursor?.sha??null)!==digest || (cursor?.last??0)!==last) return verified(base,'changed');
      for(const {row} of ordered())
        overlay.set(row.id,row.text_may_be_truncated===true?retainText(row,overlay.get(row.id)):row);
      last=head.last; digest=head.sha; result=null;latestUpdated=nextUpdated||base.updated_at;
    }
    if(!overlay.size) return base;
    if(result && base===previousBase) return result;
    const items=new Map(base.items.map(p=>[p.id,p])), aliases=new Map();
    for(const p of base.items) for(const k of [p.id,...(p.identity_aliases||[])]) aliases.set(k,p.id);
    for(const row of overlay.values()) {
      const keys=[row.id,...(row.identity_aliases||[])];
      const id=keys.map(k=>aliases.get(k)).find(Boolean)||row.id, old=items.get(id);
      const newer=!old || Date.parse(row.observed_at)>=Date.parse(old.observed_at);
      const merged=newer?mergeRows(row,old,id):mergeRows(old,row,id);
      if(old?.files?.length) merged.files=old.files;
      if(old?.discovered_at && Date.parse(old.discovered_at)<Date.parse(merged.discovered_at)) merged.discovered_at=old.discovered_at;
      items.set(id,merged);
      for(const k of keys) aliases.set(k,id);
    }
    previousBase=base;
    result={...base,items:[...items.values()],liveSequence:last,live_sha256:digest,updated_at:latestUpdated||base.updated_at};
    return result;
  }
  return Object.assign(read,{fallback:verified});
}

// The named live head is the source of this bounded, verified preview. A
// caller's loader verifies each immutable page's SHA before decoding it.
// Journal arrival order is not publication order: late historical imports
// never belong in the first screen.
const STARTUP_FILTER_PLATFORMS=new Set(['facebook','instagram','threads','tiktok','youtube','x','vk','ok','mailru','max','rutube','yandex']);
export const hasPlatformFeed=platform=>STARTUP_FILTER_PLATFORMS.has(platform);
const SOURCE_TIME=/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

const officialSocialPlatforms=new Set(['facebook','instagram','x','tiktok','vk','max','rutube']);
export const isOfficialSocialPost=post=>post.origin==='dsns'&&officialSocialPlatforms.has(post.platform);

export function officialSocialRows(...platformIndexes) {
  const rows=new Map();
  for(const index of platformIndexes){
    if(!index)continue;
    for(const platform of officialSocialPlatforms){
      for(const post of index.get(platform)||[]){
        if(post.platform===platform&&isOfficialSocialPost(post))rows.set(post.id,retainText(post,rows.get(post.id)));
      }
    }
  }
  return [...rows.values()];
}

export function startupPlatformRows(index, supplemental, platform) {
  const rows=new Map();
  for(const post of supplemental)if(post.platform===platform)rows.set(post.id,retainText(post,rows.get(post.id)));
  // Compact index is writer-derived and has priority on conflicting versions.
  for(const post of index){
    const old=rows.get(post.id);
    rows.delete(post.id);
    if(post.platform===platform)rows.set(post.id,retainText(post,old));
  }
  return [...rows.values()];
}
export async function readRecentJournalPreview(head,load,{now=Date.now(),maxPages=3,onReady}={}) {
  let cursor=head, expected=head?.last;
  const rows=new Map();
  function recentRows() {
    const dated=[];
    for(const p of rows.values()){
      if(p.sample||p.published_at_is_estimated||p.published_at_precision==='estimated'||!['general','dsns'].includes(p.origin))continue;
      const date=Date.parse(p.published_at);
      if(Number.isFinite(date)&&now-86400000<=date&&date<=now)dated.push({p,date});
    }
    const counts={general:0,dsns:0}, platformCounts=new Map(), platforms=new Map();
    const items=[];
    for(const {p} of dated.sort((a,b)=>b.date-a.date||a.p.id.localeCompare(b.p.id))){
      if(++counts[p.origin]<=100)items.push(p);
      if(!hasPlatformFeed(p.platform)||!SOURCE_TIME.test(p.published_at)||
         ![null,'source','exact'].includes(p.published_at_precision??null))continue;
      const key=p.origin+':'+p.platform, n=platformCounts.get(key)||0;
      if(n>=50)continue;
      platformCounts.set(key,n+1);
      if(!platforms.has(p.platform))platforms.set(p.platform,[]);
      platforms.get(p.platform).push(p);
    }
    return {items,platforms};
  }
  for(let n=0;cursor&&n<maxPages;n++){
    if(!fileId(cursor.id)||!(/^[a-f0-9]{64}$/).test(cursor.sha)||
       !Number.isSafeInteger(cursor.first)||!Number.isSafeInteger(cursor.last)||
       cursor.first<1||cursor.first>cursor.last||cursor.last!==expected)break;
    let page;
    try{
      page=await load(cursor);
      validateSnapshot({items:page.items,packages:[]},false);
      if(page.items.length!==cursor.last-cursor.first+1)break;
    }catch(error){
      if(error?.status===401)throw error;
      break;
    }
    // Backward traversal: prefer the newest page version of every post. An
    // update that removes a post from the fresh window cannot revive an old
    // version in an earlier page.
    for(let i=page.items.length-1;i>=0;i--){
      const row=page.items[i];
      if(!row.id)continue;
      const latest=rows.get(row.id);
      rows.set(row.id,latest?retainText(latest,row):row);
    }
    expected=cursor.first-1;cursor=page.previous;
    if(onReady){
      const {items,platforms}=recentRows();
      onReady(items,platforms);
    }
  }
  return recentRows().items;
}

// Keep a bounded preview for each platform while verifying every intervening
// page back to the last successful poll. The full archive owns older history.
export async function readLiveFeedWindow(head,load,previous=null) {
  if(!head)return previous;
  function valid(ref){
    return ref&&fileId(ref.id)&&/^[a-f0-9]{64}$/.test(ref.sha)&&
      Number.isSafeInteger(ref.first)&&Number.isSafeInteger(ref.last)&&ref.first>0&&ref.first<=ref.last;
  }
  const prior=previous?.head;
  if(!valid(head)||prior&&head.last<prior.last)throw new Error('Невірна позиція журналу стрічки.');
  const entries=[], counts=new Map(), seen=new Map();
  function retain(entry){
    const index=seen.get(entry.row.id);
    if(index!==undefined){
      if(index>=0){
        const latest=entries[index];
        const row=retainText(latest.row,entry.row);
        if(row!==latest.row)entries[index]={...latest,row};
      }
      return;
    }
    const key=JSON.stringify([entry.row.platform,entry.row.origin]);
    const count=counts.get(key)||0;
    seen.set(entry.row.id,count<150?entries.length:-1);
    if(count<150){entries.push(entry);counts.set(key,count+1);}
  }
  let cursor=head, expected=head.last, pages=0;
  while(expected>(prior?.last||0)&&(prior||pages<3)){
    if(!valid(cursor)||cursor.last!==expected||cursor.first<=(prior?.last||0))
      throw new Error('Пропущена сторінка журналу стрічки.');
    const page=await load(cursor);
    validateSnapshot({items:page.items,packages:[]},false);
    if(page.items.length!==cursor.last-cursor.first+1||page.items.some(row=>!row.id))
      throw new Error('Неповна сторінка журналу стрічки.');
    for(let i=page.items.length-1;i>=0;i--)retain({sequence:cursor.first+i,row:page.items[i]});
    expected=cursor.first-1;cursor=page.previous;pages++;
    if(expected===0?cursor!=null:!valid(cursor)||cursor.last!==expected)
      throw new Error('Невірний ланцюжок журналу стрічки.');
  }
  if(prior){
    if(cursor?.sha!==prior.sha||cursor?.id!==prior.id||cursor?.first!==prior.first)
      throw new Error('Змінена позиція журналу стрічки.');
    if(!pages)return previous;
    for(const entry of previous.entries)retain(entry);
  }
  return {head,entries};
}

export function mergeLiveFeedRows(items,baseHead,window) {
  if(!window||baseHead&&(baseHead.last>window.head.last||
    baseHead.last===window.head.last&&baseHead.sha!==window.head.sha))return items;
  const rows=new Map(items.map(row=>[row.id,row])),aliases=new Map();
  const keys=row=>[row.id,...(Array.isArray(row.identity_aliases)?row.identity_aliases:[])];
  for(const row of items)for(const key of keys(row))aliases.set(key,row.id);
  const applied=new Set();
  for(const {sequence,row} of window.entries){
    const ids=keys(row);
    const id=ids.map(key=>aliases.get(key)).find(Boolean)||row.id;
    if(applied.has(id))continue;
    applied.add(id);
    for(const key of ids)aliases.set(key,id);
    const old=rows.get(id);
    if(!old||sequence>(baseHead?.last||0)){
      const item=mergeRows(row,old,id);
      if(old?.files?.length)item.files=old.files;
      rows.set(id,item);
    }else rows.set(id,retainText(old,row));
  }
  return [...rows.values()];
}

// A missing optional index must not send this tab into a minutes-long wait
// for replay. The compact request can recover independently, even if replay
// is still running. An in-flight request never overlaps its own retries.
export function createRecentFeedRetry(read,{now=Date.now,retryMs=12000,successMs=30000}={}) {
  let next=-Infinity, flight=null, seen=null;
  return {
    reset(){next=-Infinity;flight=null;seen=null;},
    async tryRead(){
      if(flight||now()<next)return null;
      const ticket={};
      flight=ticket;
      let usable=false;
      try{
        const result=await read();
        if(flight!==ticket||!result?.items?.length)return null;
        usable=true;
        const revision=JSON.stringify([result.sha,result.head?.last,result.head?.sha]);
        if(revision===seen)return null;
        seen=revision;
        return result;
      }catch(error){
        if(flight===ticket)throw error;
        return null;
      }finally{
        if(flight===ticket){
          next=now()+(usable?successMs:retryMs);
          flight=null;
        }
      }
    },
  };
}

// A dedicated lane has its own verified writer checkpoint. Global publishing
// can continue advancing without changing a quieter platform's payload.
export function createPlatformPreviewCache(read,{now=Date.now,revalidateMs=30000}={}) {
  const rows=new Map(), attemptAt=new Map(), flights=new Map();
  let epoch=0;
  const headKey=head=>head?[head.id,head.first,head.last,head.sha].join(':'):'';
  function request(platform,onReady,onError) {
    if(flights.has(platform))return flights.get(platform);
    if(now()-(attemptAt.get(platform)??-Infinity)<revalidateMs)return null;
    attemptAt.set(platform,now());
    const current=epoch;
    const task=Promise.resolve().then(()=>current===epoch?read(platform):null).then(feed=>{
      if(!feed||current!==epoch)return;
      const previous=rows.get(platform);
      const nextSeq=feed.head?.last??0, previousSeq=previous?.head?.last??0;
      if(previous&&(nextSeq<previousSeq||feed.generatedAt<previous.generatedAt||
         nextSeq===previousSeq&&headKey(feed.head)!==headKey(previous.head)))return;
      rows.set(platform,feed);
      if(!previous||previous.sha!==feed.sha||headKey(previous.head)!==headKey(feed.head))onReady?.();
    }).catch(error=>{if(current===epoch)onError?.(error);})
      .finally(()=>{if(flights.get(platform)===task)flights.delete(platform);});
    flights.set(platform,task);
    return task;
  }
  return {
    request,
    peek:platform=>rows.get(platform)||null,
    reset(){++epoch;rows.clear();attemptAt.clear();flights.clear();}
  };
}
