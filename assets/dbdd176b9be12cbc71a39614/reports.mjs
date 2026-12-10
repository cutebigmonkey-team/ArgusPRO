import {assessment,topicLabels} from './analysis.mjs';
import {toPost} from './workspace-data.mjs';
import {archiveReport,readReportComments,partnerDelivery,innovationQuote} from './archive-report.mjs';
import {publicationTime} from './analytics-date.mjs';
const REVIEW = '—';
const PERIODS = Object.freeze({daily:'24h',zvit:'7d'});
const text = value => typeof value === 'string' ? value : '';
const safeUrl = value => {try {const u=new URL(value);return ['https:','http:'].includes(u.protocol)?u.href:'';}catch{return '';}};
const date = value => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'}) : REVIEW;
const number = value => Number.isFinite(value) ? String(value) : REVIEW;
function reportFlag(stats,key,field=key) {
  const known=stats.flag_coverage?.[field];
  if(known===0)return REVIEW;
  const count=number(stats[key]);
  return Number.isFinite(known) && known<stats.posts ? count+' (оцінено '+known+' із '+stats.posts+')' : count;
}
const staticDaily = '.doc-title,.doc-org,.sec-title,.card-lbl,.top5-label,.post-num,thead th,.rank,.spk-row-lbl,.pn-head,.pn-head-icon,.inno-row-icon,.inno-row-lbl,.partner-row-lbl,.enemy-sec-title,.enemy-row-icon,.enemy-row-lbl,.prop-num,.sm-platform-head,.sm-stat-lbl';
const staticZvit = '.ph-dept,.ph-sub,.ph-title,.ph-num,.sec,.m-lbl,.nt-hd,thead th,.lbl,.ev-n,.risk-hd,.box-hd';

// Match the registry fields used for media attribution. Ignore health,
// polling timestamps and other unrelated changes to a source.
function reportSourceRevision(sources){
  return JSON.stringify(sources.map(s=>[s?.id,s?.platform,s?.url,s?.category,
    Array.isArray(s?.references)?s.references.filter(r=>r?.kind==='verified_public_profile')
      .map(r=>r.owner_kind).sort():[]]).map(row=>JSON.stringify(row)).sort());
}

// Ignore catalog timestamps and unrelated scores so routine workspace
// refreshes do not keep rebuilding the document.
function reportScoreRevision({snapshot,analysis},cutoff) {
  const end=cutoff.getTime(),start=end-7*86400000,rows=new Map();
  for(const post of snapshot.items){
    if(post.sample || !assessment(analysis,post.id))continue;
    const at=publicationTime(post.published_at || post.publishedAt);
    if(!Number.isFinite(at) || at<start || at>end){rows.delete(post.id);continue;}
    const score=analysis.assessments[post.id];
    rows.set(post.id,[score.content_sha256,score.updated_at,score.excerpt,
      ...['topic','sentiment','risk','relevance','critical','complaint','resonance'].map(key=>score.assessments[key]?.value)]);
  }
  return JSON.stringify([...rows].sort(([a],[b])=>a.localeCompare(b)));
}

// Keep the latest real revision before filtering by time. Both templates
// can share this window instead of indexing the whole archive four times.
function reportWindow(snapshot,cutoff){
  const seen=new Set(),items=[],end=cutoff.getTime(),start=end-7*86400000;
  for(let i=snapshot.items.length-1;i>=0;i--){
    const post=snapshot.items[i];
    if(post.sample || seen.has(post.id))continue;
    seen.add(post.id);
    const at=publicationTime(post.published_at || post.publishedAt);
    if(Number.isFinite(at) && at>=start && at<=end)items.push(post);
  }
  return {...snapshot,items:items.reverse()};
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

// A failed refresh may have verified only a subset. Reuse ratings only
// against the very same complete workspace snapshot, never across revisions.
function recoverReportScores(snapshot,workspace,partial){
  const cached=workspace?.analysis;
  if(!cached || workspace.snapshot!==snapshot || snapshot.partial || snapshot.live_degraded ||
    (cached.snapshot_sha256 && cached.snapshot_sha256!==snapshot.snapshot_sha256))return partial;
  if(!partial || partial===cached)return cached;
  const assessments=Object.assign(Object.create(null),partial.assessments);
  for(const [id,row] of Object.entries(cached.assessments || {})){
    if(!assessment(cached,id))continue;
    const next=assessments[id];
    if(!Object.hasOwn(assessments,id) || (assessment(partial,id) &&
        row.content_sha256===next.content_sha256 && Date.parse(row.updated_at)>Date.parse(next.updated_at)))
      assessments[id]=row;
  }
  const latest=Date.parse(cached.updated_at);
  const updated_at=Number.isFinite(latest) && !(Date.parse(partial.updated_at)>=latest)
    ? cached.updated_at : partial.updated_at;
  return {...partial,assessments,updated_at,reports:[]};
}

// Reuse data from the signed-in workspace. Its regular refresh owns the full archive.
export function workspaceReportInputs(drive, onUnauthorized, recentForSession) {
  const readInputs=async (current = () => ({}), refreshScores = false, onPreview, signal) => {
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
        return {...inputs,analysis:fresh};
      } catch(error) {
        signal?.throwIfAborted();
        if ([401,403].includes(error.status))throw error;
        verified=recoverReportScores(inputs.snapshot,fromWorkspace(),verified);
        return {...inputs,analysis:verified,warning:verified?'Завантажено частину перевірених оцінок.':'Оцінки недоступні.'};
      }finally{reads.abort();}
    };
    try {
      if(refreshScores){
        const optional=async read=>{
          try {return await waitForReport(read(),10000,signal);}
          catch(error){signal?.throwIfAborted();if([401,403].includes(error.status))throw error;return null;}
        };
        let feedPromise,finished=false;
        const partialInputs=async(full,readError)=>{
          feedPromise??=Promise.all([
            optional(async()=>await recentForSession?.() || await drive.readRecentFeed?.()),
            optional(()=>drive.readHotFeed?.()),optional(()=>drive.readRecentTail?.()),
            optional(()=>drive.readVerifiedBase?.()),
          ]);
          const [recent,hot,tail,compact]=await feedPromise;
          if(!current())throw new Error('Сеанс завершено.');
          const feeds=[recent,hot,tail].filter(feed=>feed?.head?.sha);
          const head=feeds.reduce((newest,feed)=>!newest || feed.head.last>newest.last?feed.head:newest,null);
          const base=full || fromWorkspace()?.snapshot;
          // Preserve an entire source row for the checksum while counting its aliases only once.
          const posts=new Map(),aliases=new Map();
          const add=row=>{
            const ids=[row.id,...(Array.isArray(row.identity_aliases)?row.identity_aliases:[])];
            const matches=ids.map(id=>aliases.get(id)).filter(id=>id!==undefined);
            const key=matches[0]??row.id;
            for(const duplicate of matches)if(duplicate!==key){
              for(const alias of posts.get(duplicate)?.aliases || []){aliases.set(alias,key);ids.push(alias);}
              posts.delete(duplicate);
            }
            const group=posts.get(key) || {aliases:new Set()};
            for(const id of ids){aliases.set(id,key);group.aliases.add(id);}
            group.row=row;posts.set(key,group);
          };
          for(const row of compact?.items || [])add(row);
          for(const row of base?.items || [])add(row);
          const accept=feed=>feed && (head?feed.head?.sha===head.sha:!feed.head);
          if(accept(recent))for(const row of recent.items || [])add(row);
          if(accept(hot))for(const group of [hot.items,...hot.byPlatform.values()])
            for(const row of group)add(row);
          if(accept(tail))for(const {row} of tail.entries)add(row);
          if(!posts.size)throw readError || new Error('Не вдалося завантажити архів для довідки.');
          const partial=await withScores({snapshot:{items:[...posts.values()].map(group=>group.row),packages:[],partial:true,live_sha256:head?.sha},analysis:null});
          return partial;
        };
        // Render an interim draft during a slow replay. Only the verified
        // archive can produce a complete draft. A fast read skips the preview.
        const timer=onPreview && setTimeout(async()=>{
          try{
            const preview=await partialInputs();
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
            const cached=fromWorkspace();
            return withScores({snapshot,analysis:cached?.snapshot===snapshot?cached.analysis:null});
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
            try{partial=await partialInputs(null,readError);}
            catch(error){
              if(error!==readError)throw error;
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
    const inputs=await readInputs(current,refreshScores,onPreview,signal);
    if(!refreshScores || !drive.readCommentsCatalog || !drive.readCommentsPage)return inputs;
    const withComments=async source=>{
      const evidence=new Map(), reads=new AbortController();
      const active=signal?AbortSignal.any([signal,reads.signal]):reads.signal;
      try {
        await waitForReport(readReportComments(drive,source.snapshot.items,now,active,evidence),8000,active);
      }catch(error){
        signal?.throwIfAborted();
        if([401,403].includes(error.status)){
          if(current?.())onUnauthorized(error);
          throw error;
        }
      }finally{reads.abort();}
      return {...source,commentEvidence:evidence};
    };
    const result=await withComments(inputs);
    if(inputs.completeArchive)result.completeArchive=async()=>{
      const full=await inputs.completeArchive();
      return full ? withComments(full) : null;
    };
    return result;
  };
}

// Keep the source templates, CSS, heading text and DOM element structure.
// Replace EVERY non-label text node before the document can be displayed;
// otherwise the sample template contains plausible but fictitious incidents.
export function cleanTemplate(doc, template) {
  const keep = template === 'daily' ? staticDaily : staticZvit;
  let id = 0;
  const walker = doc.createTreeWalker(doc.body,4), nodes=[];
  while(walker.nextNode()) nodes.push(walker.currentNode);
  const seen = new Set();
  for (const node of nodes) {
    const parent=node.parentElement;
    if (!node.textContent.trim() || parent.closest(keep)) continue;
    const key='field-'+(++id);
    if(parent.matches('.p-name'))parent.dataset.office=node.textContent.split('[')[0].trim();
    if(parent.matches('.post-img-placeholder')){node.textContent='';continue;}
    node.textContent=seen.has(parent)?'':REVIEW;
    seen.add(parent);
    parent.dataset.review='true';
    if (!parent.children.length) parent.dataset.reportField=key;
  }
  for (const cell of doc.querySelectorAll('tbody td')) {
    if (!cell.textContent.trim()) {direct(cell,REVIEW);if(!cell.children.length)cell.dataset.reportField='field-'+(++id);cell.dataset.review='true';}
  }
  for (const a of doc.querySelectorAll('a')) {a.removeAttribute('href');a.removeAttribute('target');}
  // These widths/arrows encode fictional metrics in the original example.
  for (const bar of doc.querySelectorAll('.spk-bar,.sent-pos,.sent-neu,.sent-neg')) bar.style.width='0%';
  for (const arrow of doc.querySelectorAll('.ad')) arrow.textContent='';
  for (const img of doc.querySelectorAll('img')) {
    if (img.getAttribute('src') === 'dsns-emblem.svg') img.setAttribute('src',new URL('./report-templates/dsns-emblem.svg',location.href).href);
    else img.removeAttribute('src');
  }
  for(const label of doc.querySelectorAll('.inno-dsns > strong:first-child,.factcheck strong:first-child')){
    if(label.closest('.inno-dsns'))direct(label,'Потенціал для ДСНС:');
    else direct(label,'Фактчекінг:');
  }
  // The original Zvit footer attributes data to YouScan; this is a data-source
  // field, not a heading. Never misattribute ARGUS statistics to another system.
  set(doc,'.fn','Джерело: ARGUS');
  set(doc,'.nt-foot','');
  return doc;
}
function direct(el,value) {
  if (!el) return;
  const nodes=[...el.childNodes].filter(n=>n.nodeType===3);
  if (nodes.length) {nodes[0].textContent=String(value);for(const n of nodes.slice(1)) n.textContent='';}
  else el.append(el.ownerDocument.createTextNode(String(value)));
  if (!el.children.length) el.dataset.reportField ||= 'value-'+Math.random().toString(36).slice(2);
  el.dataset.review=String(value===REVIEW);
}
function set(root,selector,value,index=null) {
  const matches=[...root.querySelectorAll(selector)];
  for(const el of index===null?matches:[matches[index]]) direct(el,value);
}
function sourceLink(root,selector,post) {
  const a=root.querySelector(selector), url=safeUrl(post?.url);
  if(!a || !url) return;
  direct(a,text(post.source_name)||'Джерело ARGUS');a.href=url;a.target='_blank';a.rel='noopener noreferrer';
}
function excerpt(post) {
  const value=(text(post?.reportExcerpt)||text(post?.text)||text(post?.content)||text(post?.title)).trim();
  return value ? 'У джерелі: «'+value.slice(0,360)+(value.length>360?'…':'')+'»' : REVIEW;
}
function headline(post) {
  const title=(text(post?.reportExcerpt)||text(post?.title)||text(post?.text)||text(post?.content)).trim().split(/[\n]|(?<=[.!?])\s/u)[0];
  return title.length>100 ? title.slice(0,99).trimEnd()+'…' : title||REVIEW;
}
// Use a named detail only when the source explicitly supplies it.
function detail(post, labels) {
  const lines=(text(post?.text)||text(post?.content)).split(/[\n;]+/);
  for(const line of lines){
    const colon=line.indexOf(':');
    if(colon<0)continue;
    const key=line.slice(0,colon).trim().toLocaleLowerCase('uk');
    const value=line.slice(colon+1).trim();
    if(labels.includes(key) && value)return value.slice(0,360);
  }
  return REVIEW;
}
function fillCards(doc,selector,ids,items,fields) {
  [...doc.querySelectorAll(selector)].forEach((card,i)=>{
    const post=items.get(ids[i]);if(!post)return;
    for(const [target,kind] of Object.entries(fields)) set(card,target,kind==='headline'?headline(post):kind==='date'?date(post.published_at || post.publishedAt):kind==='source'?(text(post.source_name)||REVIEW):excerpt(post));
    sourceLink(card,'a',post);
  });
}
export function fillReport(doc,template,report,snapshot,analysis) {
  cleanTemplate(doc,template);
  const s=report.statistics, items=new Map(snapshot.items.map(post=>{
    const score=analysis?.assessments?.[post.id];
    return [post.id,assessment(analysis,post.id) && typeof score.excerpt==='string' && score.excerpt.trim()
      ? {...post,reportExcerpt:score.excerpt} : post];
  }));
  const percent = value => value == null ? REVIEW : `${value}%`;
  const partial=!!(snapshot.partial || snapshot.live_degraded);
  const coverage=partial?' · За завантаженими публікаціями':'';
  const period=(report.filters.start==null?'Увесь архів':date(new Date(report.filters.start*1000).toISOString()))+' — '+date(new Date(report.filters.end*1000).toISOString())+coverage;
  if(template==='daily') {
    set(doc,'.doc-date','Період: '+period+' | Підготовлено: '+date(report.generated_at));
    if(Number.isFinite(s.media_mentions_lower_bound) && (!partial || s.media_articles>0)){
      const mentions=partial && !s.media_mentions_lower_bound?'0 у вибірці':(partial?'≥ ':'')+s.media_mentions_lower_bound;
      set(doc,'.card-val',mentions,0);
    }
    set(doc,'.card-val',percent(s.positive_neutral_percent),1);
    set(doc,'.card-val',percent(s.negative_percent),2);
    if(Number.isFinite(s.reach_lower_bound)){
      set(doc,'.card-val','≥ '+s.reach_lower_bound,3);
      doc.querySelectorAll('.card-val')[3].title='Найбільше опубліковане охоплення одного допису за період';
    }
    const topics=report.daily_topics || report.topics || [];
    const represented=new Set(topics.map(t=>t.post_id));
    const otherPosts=(report.recent || []).filter(id=>!represented.has(id));
    [...doc.querySelectorAll('.post-card')].forEach((card,i)=>{
      const topic=topics[i], p=items.get(topic?topic.post_id:otherPosts[i-topics.length]);
      if(!p){card.hidden=i>0;if(!i)set(card,'.post-title','Теми за період не визначено');return;}
      set(card,'.post-title',topic?(topicLabels[topic.topic] || REVIEW):headline(p));
      set(card,'.post-text',excerpt(p));set(card,'.post-source',text(p.source_name)||p.platform);
      set(card,'.post-date',date(p.published_at || p.publishedAt));set(card,'.post-mentions',topic?'Дописи: '+topic.count:p.platform);
      set(card,'.post-footer span:last-child',safeUrl(p.url)?new URL(p.url).hostname:REVIEW);
      const source=card.querySelector('.post-footer span:last-child');if(source)source.title=safeUrl(p.url);
    });
    const speakers=(report.speakers||[]).filter(person=>/ДСНС/iu.test(person.role));
    [...doc.querySelectorAll('.spk-rating tbody tr')].forEach((row,i)=>{
      const person=speakers[i];if(!person)return;
      set(row,'td strong',person.name);set(row,'td',person.role,2);set(row,'.mentions',person.count);
      row.querySelector('.spk-bar').style.width=(100*person.count/speakers[0].count)+'%';
    });
    [...doc.querySelectorAll('.spk-card')].forEach((card,i)=>{
      const person=speakers[i];if(!person)return;
      set(card,'.spk-name',person.name);set(card,'.spk-pos',person.role);
      set(card,'.spk-avatar',person.name.split(/\s+/).map(word=>word[0]).join(''));
      set(card,'.spk-count','Публікацій: '+person.count);
      for(const [n,id] of person.ids.entries()){
        const p=items.get(id);if(!p)continue;
        if(!n)set(card,'.spk-row-val',headline(p),0);
        set(card,'.spk-theses li',excerpt(p),n);
        const li=card.querySelectorAll('.spk-sources li')[n];if(li)sourceLink(li,'a',p);
      }
    });
    const columns=doc.querySelectorAll('.pn-col');
    for(const [i,key] of [[0,'positive'],[1,'negative']]) if(columns[i]) fillCards(columns[i],'.pn-card',report.evidence[key],items,{'.pn-card-title':'headline','.pn-card-text':'excerpt','.pn-date':'date'});
    const innovations=report.evidence.innovation.map(id=>{
      const p=items.get(id),quote=p && innovationQuote(p);
      return quote?{...p,reportExcerpt:quote}:p;
    });
    for(const [i,card] of [...doc.querySelectorAll('.inno-card')].entries()){
      const p=innovations[i];if(!p)continue;
      set(card,'.inno-title',headline(p));
      set(card,'.inno-row-content',excerpt(p),0);
      set(card,'.inno-row-content',detail(p,['проблема','завдання']),1);
      set(card,'.inno-dsns',detail(p,['потенціал для дснс','застосування для дснс']));
      set(card,'.inno-country',detail(p,['країна','розробник']));
      set(card,'.inno-card-footer span',[p.source_name,date(p.published_at || p.publishedAt)].filter(Boolean).join(' · '));
      sourceLink(card,'a',p);
    }
    set(doc,'.inno-summary',innovations[0]?excerpt(innovations[0]):REVIEW);
    for(const [i,card] of [...doc.querySelectorAll('.partner-card')].entries()){
      const p=items.get(report.evidence.partners[i]);if(!p)continue;
      const delivery=partnerDelivery(p,assessment(analysis,p.id)?.topic?.value==='partners');
      if(!delivery)continue;
      const donor=delivery.donor || detail(p,['донор','партнер','передав','передала']);
      const delivered=delivery.delivered || detail(p,['що передано','передано','допомога']);
      const recipient=delivery.recipient || detail(p,['отримувач','одержувач']);
      const quote=excerpt({reportExcerpt:delivery.quote});
      set(card,'.partner-donor-name',donor);
      set(card,'.partner-org',detail(p,['організація']));
      set(card,'.partner-row-val',delivered,0);
      set(card,'.partner-row-val',recipient,1);
      set(card,'.partner-row-val',quote,2);
      set(doc,'.partner-sum-donor',donor,i);
      set(doc,'.partner-sum-what',delivered!==REVIEW?delivered:quote,i);
      sourceLink(card,'.partner-sources a',p);
    }
    const notices=(report.evidence.civilEmergencies || []).map(id=>items.get(id)).filter(Boolean);
    const eventCards=doc.querySelectorAll('.enemy-card');
    const civilRows=doc.querySelectorAll('.civil-list li');
    for(const [i,p] of notices.entries()){
      const row=civilRows[i];
      if(row){
        set(row,'strong',headline(p));
        direct(row,excerpt(p));
        sourceLink(row,'a',p);
      }
      const card=eventCards[i];
      if(card){
        set(card,'.enemy-event-title',headline(p));
        set(card,'.enemy-location',date(p.published_at || p.publishedAt));
        set(card,'.enemy-row-val',excerpt(p),0);
        sourceLink(card,'.enemy-source a',p);
      }
    }
    for(const [i,id] of (report.evidence.officialCorrections || []).entries()){
      const p=items.get(id), field=doc.querySelectorAll('.prop-text')[i];
      if(p && field){
        set(field,'strong','Офіційне спростування · '+(p.source_name || p.platform));
        direct(field,excerpt(p)+' '+safeUrl(p.url));
      }
    }
    const crisis=[...new Set([...report.evidence.critical,...report.evidence.complaints])];
    for(const [i,card] of [...doc.querySelectorAll('.crisis-card')].entries()){
      const p=items.get(crisis[i]);if(!p)continue;
      set(card,'.crisis-quote',excerpt(p));set(card,'.crisis-platform-badge',p.platform);
      set(card,'.crisis-meta span',text(p.source_name)||REVIEW,0);
      set(card,'.crisis-meta span',date(p.published_at || p.publishedAt),1);
      const a=assessment(analysis,p.id);
      const metrics=toPost(p), reactions=[];
      if(metrics.likesKnown)reactions.push('Реакції: '+metrics.likes);
      const observed=report.observed_comments?.[p.id];
      if(observed)reactions.push('Коментарі: ≥ '+observed);
      else if(metrics.commentsKnown)reactions.push('Коментарі: '+metrics.commentsCount);
      if(reactions.length)set(card,'.crisis-reactions',reactions.join(' · '));
      const kind=[a?.complaint?.value===true?'Скарга':'',a?.critical?.value===true?'Критичне повідомлення':''].filter(Boolean).join(' · ');
      if(kind)set(card,'.crisis-card-head > span:nth-child(2)',kind);
      const risk=a?.risk?.value;
      const levels={high:'Високий',medium:'Середній',low:'Низький'};
      if(Object.hasOwn(levels,risk))set(card,'.crisis-level',levels[risk]);
      sourceLink(card,'.crisis-meta a',p);
    }
    const platformGrid=doc.querySelector('.sm-platforms');
    const cardTemplate=platformGrid.querySelector('.sm-platform-card').cloneNode(true);
    const definitions=[
      ['telegram','.sm-tg',['likes','comments','views']],
      ['facebook','.sm-fb',['likes','comments','shares']],
      ['instagram','.sm-ig',['likes','comments',null]],
      ['x','.sm-tw',['likes','comments','shares']],
      ['threads','.sm-th',['likes','comments','shares']],
    ];
    const fixed=new Map(definitions.map(([platform,selector,keys])=>[platform,{selector,keys}]));
    const labels={youtube:'YouTube',tiktok:'TikTok',vk:'VK',ok:'OK',rss:'RSS',website:'Сайти',mailru:'Mail.ru',max:'MAX',gdelt:'GDELT',wordpress:'WordPress'};
    for(const [platform,row] of Object.entries(report.platform_metrics || {})){
      const definition=fixed.get(platform);
      let card;
      if(definition)card=platformGrid.querySelector(definition.selector).closest('.sm-platform-card');
      else {
        card=cardTemplate.cloneNode(true);
        const header=card.querySelector('.sm-platform-head');
        header.classList.remove('sm-tg');
        header.style.backgroundColor='#1e3a6e';
        direct(header,Object.hasOwn(labels,platform)?labels[platform]:platform);
        platformGrid.append(card);
      }
      const keys=definition?.keys || ['likes','comments','views'];
      keys.forEach((key,i)=>{
        const stat=row[key];
        if(stat?.known)set(card,'.sm-stat-val',(partial || stat.lower_bound || stat.known<row.posts?'≥ ':'')+stat.total,i);
      });
      const interactions=[row.likes,row.comments,row.shares].filter(stat=>stat?.known);
      const totals=['Публікацій: '+(partial?'≥ ':'')+row.posts];
      if(interactions.length)totals.push('Відомі взаємодії: ≥ '+interactions.reduce((n,stat)=>n+stat.total,0));
      set(card,'.sm-total',totals.join(' · '));
    }
    set(doc,'.pn-priority',s.assessed?`Критичні — ${reportFlag(s,'critical')}, скарги — ${reportFlag(s,'complaints','complaint')}, резонанс — ${reportFlag(s,'resonance')}.`:REVIEW);
    // The denominator may be just one neutral publication in a large
    // archive. Keep it next to the summary, including on printed copies.
    const coverageLabel='Тональність визначено для '+(s.sentiment_classified || 0)+' із '+s.posts+' публікацій'+(partial?' у вибірці':'')+'.';
    set(doc,'.pn-priority > span > strong',coverageLabel);
    set(doc,'.pn-priority > span','');
    set(doc,'.pn-empty',s.sentiment_classified?'Позитивних — '+s.positive+', нейтральних — '+s.neutral+', негативних — '+s.negative+'.':'');
    set(doc,'.pn-empty strong',coverageLabel);
    for(const [i,key,label] of [[0,'positive','Позитивний'],[1,'neutral','Нейтральний'],[2,'negative','Негативний']])
      set(doc,'.sent-lbl',`${label} — ${s.sentiment_classified ? s[key]+' / '+s.sentiment_classified : REVIEW}`,i);
    for(const [selector,key] of [['.sent-pos','positive'],['.sent-neu','neutral'],['.sent-neg','negative']]){
      const bar=doc.querySelector(selector);
      if(bar&&s.sentiment_classified>0)bar.style.width=(100*s[key]/s.sentiment_classified)+'%';
    }
  } else {
    set(doc,'.ph-date',period);
    const available=[...(report.speakers||[])];
    for(const person of doc.querySelectorAll('.person')){
      const field=person.querySelector('.p-name'), office=field?.dataset.office;
      if(!office)continue;
      const normalized=office.toLocaleLowerCase('uk');
      const role={'міністр':'міністр внутрішніх справ','державний секретар':'державний секретар мвс','заступник міністра':'заступник міністра внутрішніх справ'}[normalized] || normalized;
      const index=available.findIndex(speaker=>speaker.role.toLocaleLowerCase('uk')===role);
      direct(field,office);
      if(index<0)continue;
      const [speaker]=available.splice(index,1);direct(field,office+' · '+speaker.name);
      set(person,'.val',speaker.count,0);
      if(Number.isFinite(speaker.reach_lower_bound))set(person,'.val','≥ '+speaker.reach_lower_bound,1);
      speaker.ids.forEach((id,i)=>{
        const p=items.get(id);if(!p)return;
        set(person,'.dh',date(p.published_at || p.publishedAt),i);
        set(person,'.bi',excerpt(p)+' '+safeUrl(p.url),i);
      });
    }
    set(doc,'.m-val',(partial && s.posts?'≥ ':'')+number(s.posts),1);
    const interactions=s.engagement ?? s.known_interactions;
    const lowerBound=partial || s.engagement==null;
    set(doc,'.m-val',interactions==null?REVIEW:(lowerBound?'≥ ':'')+number(interactions),2);
    set(doc,'.m-val',reportFlag(s,'criticism'),4);
    if(s.negative_media!=null)set(doc,'.m-val',s.negative_media,5);
    if(Number.isFinite(s.official_rebuttals))set(doc,'.m-val','Спростувань: '+s.official_rebuttals+(partial?' у вибірці':''),6);
    if(Number.isFinite(s.declaration_mentions))set(doc,'.m-val','Публікацій: '+s.declaration_mentions+(partial?' у вибірці':''),7);
    set(doc,'.m-val',percent(s.negative_percent),3);

    for(const [i,table] of [...doc.querySelectorAll('table.nt')].entries()){
      const tone=['positive','negative'][i], rows=report.narratives?.[tone] || [];
      set(table,'thead th',period,2);
      for(const [n,tr] of [...table.querySelectorAll('tbody tr')].entries()){
        const entry=rows[n], p=items.get(entry?.post_id);if(!p)continue;
        set(tr,'td','Тема оцінених публікацій (не підтверджений наратив): '+topicLabels[entry.topic]+' · '+excerpt(p),0);
        if(!partial)set(tr,'td',new Intl.NumberFormat('uk-UA',{maximumFractionDigits:2}).format(entry.count/7)+' публ./добу',1);
        set(tr,'td',(partial?'≥ ':'')+entry.count,2);
      }
    }
    // Distinct incidents, disinformation and named-person activity have no
    // verified structured evidence. Their existing slots remain marked.
    const highlights=[...new Set([...(report.evidence.top||[]),...(report.evidence.critical||[]),...(report.recent||[])])];
    [...doc.querySelectorAll('.ev > div:last-child')].forEach((el,i)=>{
      const p=items.get(highlights[i]);if(p)direct(el,[excerpt(p),date(p.published_at || p.publishedAt),safeUrl(p.url)].join(' · '));
    });
    const tv=(report.platforms||[]).find(p=>p.platform==='youtube');
    const descriptions=doc.querySelectorAll('.page:last-of-type .txt');
    if(descriptions[0] && tv)direct(descriptions[0],['YouTube — '+tv.posts,...(s.video_channels||[])].join(' · '));
    if(descriptions[1] && s.video_sentiment){
      const v=s.video_sentiment;
      if(v.positive+v.neutral+v.negative)direct(descriptions[1],`Позитивні — ${v.positive}, нейтральні — ${v.neutral}, негативні — ${v.negative}.`);
    }
    const videos=(report.evidence.negativeVideos||[]).map(id=>items.get(id)).filter(Boolean);
    if(descriptions[1] && videos.length)direct(descriptions[1],[descriptions[1].textContent,...videos.map(headline)].join(' · '));
    const letters=doc.querySelector('.box-hd.yel')?.parentElement;
    if(letters)for(const [i,id] of (report.evidence.correspondence||[]).entries()){
      const p=items.get(id);if(p)set(letters,'.bi',excerpt(p)+' '+safeUrl(p.url),i);
    }
    const attention=doc.querySelector('.box-hd.red')?.parentElement.querySelector('.bi');
    if(attention && s.assessed)direct(attention,`Серед ${s.assessed} оцінених дописів: скарг — ${reportFlag(s,'complaints','complaint')}, критичних повідомлень — ${reportFlag(s,'critical')}.`);
    if(attention && !s.assessed)direct(attention,'Оцінено дописів: 0 із '+s.posts);
    const risks=report.evidence.reputationRisks||[];
    [...doc.querySelectorAll('.ri')].forEach((el,i)=>{const p=items.get(risks[i]);if(p)direct(el,excerpt(p)+' '+safeUrl(p.url));});
  }
  // Give missing measurements and classifications a specific result on Generate.
  // Preserve review status in the exported document and keep the blank form intact.
  const missing=(selector,value)=>{
    for(const field of doc.querySelectorAll(selector)){
      if(field.dataset.review!=='true')continue;
      direct(field,value);
      field.dataset.review='true';
    }
  };
  if(template==='daily'){
    missing('.card:nth-child(1) .card-val','Немає даних ЗМІ');
    missing('.card:nth-child(2) .card-val,.card:nth-child(3) .card-val','Без оцінки');
    missing('.card:nth-child(4) .card-val','Не вказано');
    missing('.pn-priority','Оцінено дописів: '+s.assessed+' із '+s.posts);
    missing('.spk-rating tbody tr:first-child td strong','Спікерів не встановлено');
    missing('.enemy-event-title,.civil-list li > strong','Немає повідомлень про цивільні НС');
    missing('.prop-text > strong','Офіційних спростувань не виявлено');
    missing('.factcheck > span:last-child','Окремої перевірки не зафіксовано');
    if(!s.sentiment_classified){
      const known=Number.isInteger(s.sentiment_not_applicable) && Number.isInteger(s.sentiment_unknown);
      const status=s.assessed && known
        ? `не застосовується до ДСНС: ${s.sentiment_not_applicable}; невизначено: ${s.sentiment_unknown}; не оцінено: ${s.posts-s.assessed}`
        : 'без оцінок';
      missing('.pn-card-title',s.assessed&&known?'Немає визначеної тональності до ДСНС':'Немає оцінок тональності');
      for(const field of doc.querySelectorAll('.sent-lbl'))direct(field,field.textContent.replace(REVIEW+' '+REVIEW,REVIEW+' '+status));
    }
    for(const card of doc.querySelectorAll('.sm-platform-card')){
      const total=card.querySelector('.sm-total');
      if(total.dataset.review==='true')direct(total,'Публікацій: 0'+(partial?' у вибірці':''));
    }
  }else{
    missing('.m-row:first-child .m-val','Не встановлено');
    missing('.m-val','Немає даних');
  }
  // Keep unavailable quantities compact in the metric grid. Mark missing
  // evidence explicitly in the corresponding narrative section.
  const emptyText=template==='daily'
    ? ['.spk-name','.pn-card-title','.inno-summary','.inno-title','.partner-sum-what','.partner-donor-name','.enemy-event-title','.civil-list li > strong','.prop-text > strong','.crisis-quote','.pn-priority']
    : ['.p-body .bi','.ev > div:last-child','.ri','.txt','.box-bd .bi','table.nt tbody td:first-child'];
  for(const field of doc.querySelectorAll(emptyText.join(','))){
    if(field.dataset.review!=='true' || field.textContent.trim()!==REVIEW)continue;
    direct(field,partial?'Немає даних у вибірці':'Немає даних за період');
    field.dataset.review='true';
  }
  return doc;
}

export function createReportsController(loadInputs, reportSources = () => []) {
  let snapshot=null, analysis=null, session=0, mountedTitle, generated=null;
  let completeInput=null, resumeFromWorkspace=null, selectedPeriod='daily';
  const drafts=new Map();
  const staleScores=candidate=>{
    const prior=Date.parse(generated.inputs.analysis?.updated_at),next=Date.parse(candidate.analysis?.updated_at);
    return Number.isFinite(prior) && Number.isFinite(next) && next<prior;
  };
  const freshScores=(candidate,cutoff)=>{
    if(!candidate.analysis || staleScores(candidate))return false;
    return reportScoreRevision(candidate,cutoff)!==generated.scoreRevision;
  };
  return {
    update(s,a,{completeAt=0}={}) {
      snapshot=s;analysis=a;
      completeInput=Number.isFinite(completeAt) && completeAt>0 && s && !s.partial && !s.live_degraded
        ? {snapshot:s,analysis:a,completeAt} : null;
      if(completeInput || generated)resumeFromWorkspace?.();
    },
    isMounted() {return !!mountedTitle?.isConnected;},
    clear() {snapshot=null;analysis=null;generated=null;mountedTitle=null;completeInput=null;resumeFromWorkspace=null;selectedPeriod='daily';drafts.clear();session++;},
    mount(main) {
      resumeFromWorkspace=null;
      const current=session;
      const el=(tag,cls,value)=>{const e=document.createElement(tag);e.className=cls||'';if(value!=null)e.textContent=value;return e;};
      const title=el('h1','page-header__title','Аналітична довідка');main.append(title);mountedTitle=title;
      if(!snapshot) {main.append(el('p','empty-state','Увійдіть, щоб відкрити архів.'));return;}
      const grid=el('div','reports-one-click'), card=el('div','report-generation-actions');
      const preview=el('div','section-card'), header=el('div','report-preview-header'), tools=el('div','report-preview-header__toolbar');
      header.append(el('div','report-preview-header__title','Попередній перегляд довідки'),tools);preview.append(header);
      const notice=el('p','report-summary-box');
      notice.setAttribute('role','status');preview.append(notice);
      const frame=el('iframe','report-preview-frame');frame.title='Попередній перегляд довідки';frame.style.cssText='width:100%;border:0';frame.hidden=true;
      frame.setAttribute('sandbox','allow-same-origin allow-modals');preview.append(frame);
      grid.append(card,preview);main.append(grid);
      const button=(parent,label,fn)=>{const b=el('button','report-toolbar-btn',label);b.onclick=fn;parent.append(b);return b;};
      let active=null, activeKey='', editable=false, ready=false, request=0, previewSize;
      let userDraft=false, period=selectedPeriod;
      let editRevision=0, generationRequest=null, latestGeneration=null;
      const capture=()=>{if(userDraft && ready && active) drafts.set(activeKey,{html:frame.contentDocument.documentElement.outerHTML,status:active.status,report:active.report,edited:active.edited});};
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
      const loadTemplate=async name=>{
        const response=await fetch('./report-templates/'+name+'.html',{credentials:'omit'});
        if(!response.ok)throw new Error('Шаблон недоступний. Оновіть сторінку та спробуйте ще раз.');
        return new DOMParser().parseFromString(await response.text(),'text/html');
      };
      const show=(doc,seq)=>{
        // Both template and generated document have the same element order.
        // Stable addresses let a heading, table cell or mixed-text row retain
        // its edits without making the row's markup itself editable.
        if(!doc.documentElement.hasAttribute('data-editor-fields')) {
          [...doc.body.querySelectorAll('*')].forEach((el,index)=>{
            if(el.closest('script,style,svg,template'))return;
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
        ready=!!active;editState();approve.disabled=!active || (active.manual && !active.edited);approve.textContent=active?.status==='approved'?'Завантажити затверджену довідку':'Затвердити та завантажити';print.disabled=!active;
        doc.addEventListener('input',event=>{
          const field=event.target;
          if(!editable || !field.dataset.reportField)return;
          field.dataset.review=String(!field.textContent.trim()||field.textContent.trim()===REVIEW);
          if(active){editRevision++;active.edited=true;approve.disabled=false;capture();}
        });
      };
      const generate=async(resumeCutoff=null)=>{
        if(generationRequest){
          generationRequest.abort(new Error('Генерацію скасовано.'));
          return;
        }
        const controller=new AbortController();
        latestGeneration?.abort();
        latestGeneration=generationRequest=controller;
        generateButton.textContent='Скасувати генерацію';
        const revision=editRevision,now=resumeCutoff || new Date();
        const valid=()=>!controller.signal.aborted && current===session && title.isConnected && editRevision===revision;
        const getCurrent=()=>valid()?{snapshot,analysis}:null;
        notice.textContent='Завантаження…';
        let finalized=false, completedFromWorkspace=false;
        try {
          const templates=waitForReport(Promise.all([loadTemplate('daily'),loadTemplate('zvit')]),15000,controller.signal);
          const present=([dailyDoc,zvitDoc],inputs,interim,fromWorkspace=false)=>{
            if(!valid() || (interim && finalized && !fromWorkspace))return;
            if(completedFromWorkspace && !fromWorkspace){
              // The workspace can finish replay before this read finishes
              // checking scores and comments. Only enrich that exact archive.
              if(interim || inputs.snapshot!==generated.inputs.snapshot || inputs.snapshot.partial || inputs.snapshot.live_degraded)return;
              const previous=generated.inputs;
              const newer=freshScores(inputs,now);
              if(!newer && !inputs.commentEvidence?.size)return;
              inputs={...previous,analysis:newer?inputs.analysis:previous.analysis,
                commentEvidence:new Map([...(previous.commentEvidence || []),...(inputs.commentEvidence || [])])};
            }
            const summary={}, sources=reportSources(), recent=reportWindow(inputs.snapshot,now);
            for(const [name,doc] of [['daily',dailyDoc],['zvit',zvitDoc]]){
              const selection={period:PERIODS[name],platform:'all',region:'all',dsns:false};
              const r=archiveReport(recent,inputs.analysis,selection,now,sources,inputs.commentEvidence);
              summary[name]={report:r,doc:fillReport(doc.cloneNode(true),name,r,recent,inputs.analysis)};
            }
            const next=begin();drafts.clear();
            generated={inputs,summary,interim,scoreRevision:reportScoreRevision(inputs,now),
              sourceRevision:reportSourceRevision(sources)};
            userDraft=false;showGenerated(period,next);
            if(!fromWorkspace && (inputs.snapshot.partial || inputs.snapshot.live_degraded))resumeFromWorkspace?.();
          };
          // A timed-out replay can fail before the workspace's next refresh
          // succeeds. Upgrade this untouched draft from that verified result,
          // keeping its original period cutoff and the selected template.
          resumeFromWorkspace=()=>{
            const ready=completeInput;
            if(!valid() || !generated)return;
            const prior=generated;
            const upgrade=ready && ready.completeAt>=now.getTime() &&
              (ready.snapshot!==prior.inputs.snapshot || ready.analysis!==prior.inputs.analysis) &&
              (prior.inputs.snapshot.partial || prior.inputs.snapshot.live_degraded ||
                (!staleScores(ready) && (freshScores(ready,now) || (completedFromWorkspace && ready.snapshot!==prior.inputs.snapshot))));
            if(!upgrade && prior.sourceRevision===reportSourceRevision(reportSources()))return;
            void templates.then(docs=>{
              if(!valid() || ready!==completeInput || generated!==prior)return;
              if(!upgrade){
                // Registry-only refresh: keep even a partial draft's original
                // cutoff, scores and comments, and let the full read finish.
                present(docs,prior.inputs,prior.interim,true);
                return;
              }
              completedFromWorkspace=true;
              present(docs,{...ready,commentEvidence:generated.inputs.commentEvidence},false,true);
            }).catch(()=>{});
          };
          const preview=async inputs=>present(await templates,inputs,true);
          const [docs,inputs]=await Promise.all([templates,resumeCutoff?null:
            loadInputs?waitForReport(loadInputs(getCurrent,true,preview,controller.signal,now),90000,controller.signal):getCurrent()]);
          finalized=true;
          if(valid()){
            if(resumeCutoff)resumeFromWorkspace?.();
            else present(docs,inputs,false);
            if(inputs?.completeArchive){
              const failed=error=>{
                if(!valid() || completedFromWorkspace)return;
                generated.inputs.warning=error?.message || 'Повний архів недоступний. Показано часткову довідку.';
                notice.textContent=generated.inputs.warning;
              };
              inputs.completeArchive().then(full=>{
                if(!valid())return;
                if(full)present(docs,full,false);else failed();
              }).catch(failed);
            }
          }
          else if(current===session && title.isConnected && editRevision!==revision){
            if(generated)generated.interim=false;
            notice.textContent='Збережено відредаговану чернетку.';
          }
        }catch(e){if(current===session && title.isConnected && !completedFromWorkspace){
          if(generated){generated.interim=false;generated.inputs={...generated.inputs,warning:e.message};}
          notice.textContent=e.message;
        }} finally {
          finalized=true;
          generationRequest=null;
          generateButton.textContent='Згенерувати довідку';
        }
      };
      const showGenerated=(name,seq=begin())=>{
        if(!generated)return;
        approve.textContent='Затвердити та завантажити';
        period=selectedPeriod=name;
        const {inputs,summary}=generated;
        const {report,doc}=summary[name];
        const digest=inputs.snapshot.snapshot_sha256 || inputs.analysis?.snapshot_sha256 || null;
        const key=JSON.stringify([digest,inputs.snapshot.live_sha256,name,inputs.analysis?.updated_at,report.generated_at]);
        const saved=drafts.get(key);
        const html=saved?.html||doc.documentElement.outerHTML;
        active={report:saved?.report||report,snapshot:inputs.snapshot,digest,status:saved?.status||'draft'};
        activeKey=key;
        show(new DOMParser().parseFromString(html,'text/html'),seq);
        markPeriod(name);
        notice.textContent=generated.interim?'Часткова довідка. Завантажуємо повний архів…':inputs.warning||'';
      };
      const markPeriod=name=>{
        dailyButton.setAttribute('aria-pressed',String(name==='daily'));
        weekButton.setAttribute('aria-pressed',String(name==='zvit'));
      };
      const openPeriod=name=>{
        if(generated){showGenerated(name);return;}
        const seq=begin();
        period=selectedPeriod=name;
        markPeriod(name);
        const currentForm=()=>session===current && title.isConnected && seq===request && !generated;
        loadTemplate(name).then(doc=>{
          if(!currentForm())return;
          activeKey='manual-'+name;
          const saved=drafts.get(activeKey);
          active={manual:true,edited:!!saved?.edited,status:saved?.status||'draft',snapshot:{items:[]},digest:null,
            report:{template:name,origin:'manual',evidence:{}}};
          userDraft=!!saved;
          show(saved?new DOMParser().parseFromString(saved.html,'text/html'):cleanTemplate(doc,name),seq);
        }).catch(error=>{
          if(currentForm() && !notice.textContent)notice.textContent=error.message;
        });
      };
      const generateButton=button(card,'Згенерувати довідку',()=>generate());
      const dailyButton=button(tools,'Довідка за добу',()=>openPeriod('daily'));
      const weekButton=button(tools,'Огляд за тиждень',()=>openPeriod('zvit'));
      const edit=button(tools,'Редагувати',()=>{
        if(!ready || !active)return;
        if(active.status==='approved'){
          active.status='draft';approve.textContent='Затвердити та завантажити';
        }
        editRevision++;userDraft=true;editable=!editable;editState();capture();
      });
      const print=button(tools,'Друк',()=>{if(ready)frame.contentWindow.print();});
      const approve=button(tools,'Затвердити та завантажити',()=>{
        if(!active||!ready)return;
        const doc=frame.contentDocument;
        // Approval records review of the complete draft, including visibly
        // unresolved fields; no AI inference is promoted to a verified fact.
        editRevision++;userDraft=true;active.status='approved';editable=false;editState();capture();
        const sourceIds=new Set([...Object.values(active.report.evidence).flat(),...(active.report.topics||[]).map(t=>t.post_id),...(active.report.daily_topics||[]).map(t=>t.post_id),...(active.report.speakers||[]).flatMap(s=>s.ids),...(active.report.recent||[])]);
        const artifact={format:'argus-reviewed-report-v1',status:'approved',approved_at:new Date().toISOString(),
          snapshot_sha256:active.digest,report:active.report,html:doc.documentElement.outerHTML,
          sources:active.snapshot.items.filter(p=>sourceIds.has(p.id))
            .map(p=>({id:p.id,url:safeUrl(p.url),published_at:p.published_at,text:p.text})),
          unresolved_fields:[...doc.querySelectorAll('[data-review="true"]')].map(e=>e.dataset.reportField||e.className)};
        const url=URL.createObjectURL(new Blob([JSON.stringify(artifact,null,2)],{type:'application/json'}));
        const a=el('a');a.href=url;a.download='argus-report-reviewed.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
        notice.textContent='Довідку завантажено.';
        approve.textContent='Завантажити затверджену довідку';
      });
      edit.disabled=approve.disabled=print.disabled=true;
      openPeriod(selectedPeriod);
      // Navigation disconnects the original generation's view. Rebind an
      // untouched draft for archive completion or newly verified scores, retaining
      // its original period cutoff without rereading the archive or the provider.
      if(generated){
        resumeFromWorkspace=()=>{
          const cutoff=new Date(generated.summary.daily.report.generated_at);
          if(current!==session || !title.isConnected || drafts.size || generationRequest || !Number.isFinite(cutoff.getTime()))return;
          if(generated.sourceRevision===reportSourceRevision(reportSources()) &&
              (!completeInput || completeInput.completeAt<cutoff.getTime() ||
                (!generated.inputs.snapshot.partial && !generated.inputs.snapshot.live_degraded && !freshScores(completeInput,cutoff))))return;
          void generate(cutoff);
        };
        resumeFromWorkspace();
      }
    }
  };
}
