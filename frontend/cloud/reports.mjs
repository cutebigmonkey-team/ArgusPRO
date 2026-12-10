import {assessment,recoverArchiveScores,topicLabels} from './analysis.mjs';
import {toPost,uniqueArchivePosts} from './workspace-data.mjs';
import {archiveReport,readReportComments,partnerDelivery,innovationQuote,publicFeedback,correspondenceQuote} from './archive-report.mjs';
import {publicationTime} from './analytics-date.mjs';
const REVIEW = '—';
const PERIODS = Object.freeze({daily:'24h',zvit:'7d'});
const text = value => typeof value === 'string' ? value : '';
const safeUrl = value => {try {const u=new URL(value);return ['https:','http:'].includes(u.protocol)?u.href:'';}catch{return '';}};
const date = value => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'}) : REVIEW;
const number = value => Number.isFinite(value) ? String(value) : REVIEW;
// The general feed also shows legacy posts without an origin. Keep this
// subset explicit and count each archive identity in just one feed.
function coverageLine(s) {
  const counts=s.origins;
  const detail=['Усього публікацій — '+s.posts];
  if(counts && counts.general+counts.unknown+counts.dsns===s.posts){
    const unmarked=counts.unknown?' (без позначки джерела — '+counts.unknown+')':'';
    detail.push('«Всі пости» — '+(counts.general+counts.unknown)+unmarked,'«ДСНС ресурси» — '+counts.dsns);
  }
  detail.push(s.posts?'Тональність щодо ДСНС визначено для '+(s.sentiment_classified||0)+' із '+s.posts:'Публікацій для оцінки немає');
  const missing=s.posts-(s.sentiment_classified||0);
  const remainder=missing?' Без визначеної тональності — '+missing+'.':'';
  const tone=s.post_tone;
  const general=tone && s.posts?' Загальний тон текстів (оцінка моделі) — позитивних '+tone.positive+
    ', нейтральних '+tone.neutral+', негативних '+tone.negative+', без оцінки '+tone.unclassified+'.':'';
  return detail.join(' · ')+'.'+remainder+general;
}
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
  for(const post of uniqueArchivePosts(snapshot.items)){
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
  const end=cutoff.getTime(),start=end-7*86400000;
  const items=uniqueArchivePosts(snapshot.items).filter(post=>{
    const at=publicationTime(post.published_at || post.publishedAt);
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
        if(fresh?.incomplete)return {...inputs,analysis:recoverArchiveScores(inputs.snapshot,fromWorkspace(),fresh),
          warning:'Завантажено частину перевірених оцінок.'};
        return {...inputs,analysis:fresh};
      } catch(error) {
        signal?.throwIfAborted();
        if ([401,403].includes(error.status))throw error;
        verified=recoverArchiveScores(inputs.snapshot,fromWorkspace(),verified);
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
          const rows=[...(compact?.items || []),...(base?.items || [])];
          const accept=feed=>feed && (head?feed.head?.sha===head.sha:!feed.head);
          if(accept(recent))for(const row of recent.items || [])rows.push(row);
          if(accept(hot))for(const group of [hot.items,...hot.byPlatform.values()])
            for(const row of group)rows.push(row);
          if(accept(tail))for(const {row} of tail.entries)rows.push(row);
          const items=uniqueArchivePosts(rows);
          if(!items.length)throw readError || new Error('Не вдалося завантажити архів для довідки.');
          const partial=await withScores({snapshot:{items,packages:[],partial:true,live_sha256:head?.sha},analysis:null});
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
  const value=[post?.reportExcerpt,post?.text,post?.content,post?.title].map(v=>text(v).trim()).find(v=>/\p{L}/u.test(v));
  return value ? 'У джерелі: «'+value.slice(0,360)+(value.length>360?'…':'')+'»' : REVIEW;
}
function dailyMentions(evidence,negative){
  const rated=negative?evidence.negative:evidence.positive;
  const examples=negative?evidence.publicComplaints:evidence.publicThanks;
  return [...new Set([...rated,...(examples||[])])];
}
const crisisExamples=e=>[...new Set([...e.critical,...e.complaints,...(e.publicComplaints||[])])];
function feedbackExample(post){
  const literal=publicFeedback(post);
  return literal?{...post,reportExcerpt:literal.quote}:post;
}
function headline(post) {
  // A standalone alert symbol or an emoji-only title is not a subject.
  for(const value of [post?.reportExcerpt,post?.title,post?.text,post?.content]){
    for(const part of text(value).split(/[\n]|(?<=[.!?])\s/u)){
      const title=part.trim().replace(/^[\p{Extended_Pictographic}\uFE0F\u200D\p{Emoji_Modifier}!\s]+/u,'');
      if(!/\p{L}/u.test(title))continue;
      return title.length>100 ? title.slice(0,99).trimEnd()+'…' : title;
    }
  }
  return REVIEW;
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
  const s=report.statistics, items=new Map(uniqueArchivePosts(snapshot.items).map(post=>{
    const score=analysis?.assessments?.[post.id];
    return [post.id,assessment(analysis,post.id) && typeof score.excerpt==='string' && score.excerpt.trim()
      ? {...post,reportExcerpt:score.excerpt} : post];
  }));
  const percent = value => value == null ? REVIEW : `${value}%`;
  const partial=!!(snapshot.partial || snapshot.live_degraded);
  const coverage=partial?' · За завантаженими публікаціями':'';
  const period=(report.filters.start==null?'Увесь архів':date(new Date(report.filters.start*1000).toISOString()))+' — '+date(new Date(report.filters.end*1000).toISOString())+coverage;
  if(template==='daily') {
    set(doc,'.doc-date','Період: '+period+' | Підготовлено: '+date(report.generated_at)+'\n'+coverageLine(s));
    for(const field of doc.querySelectorAll('.doc-date'))field.style.whiteSpace='pre-line';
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
    for(const [i,col] of [...columns].entries()){
      const ids=dailyMentions(report.evidence,i);
      fillCards(col,'.pn-card',ids,items,{'.pn-card-title':'headline','.pn-card-text':'excerpt','.pn-date':'date'});
      const rated=i?report.evidence.negative:report.evidence.positive;
      for(const [n,card] of [...col.querySelectorAll('.pn-card')].entries()){
        const post=items.get(ids[n]);
        if(!post || rated.includes(post.id))continue;
        set(card,'.pn-card-title',i?'Публічна скарга · позиція автора':'Публічна подяка');
        set(card,'.pn-card-text',excerpt(feedbackExample(post)));
      }
    }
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
    const civilRows=doc.querySelectorAll('.civil-list li');
    for(const [i,p] of notices.entries()){
      const row=civilRows[i];
      if(row){
        set(row,'strong',headline(p));
        direct(row,excerpt(p));
        sourceLink(row,'a',p);
      }
    }
    for(const [i,id] of (report.evidence.officialCorrections || []).entries()){
      const p=items.get(id), field=doc.querySelectorAll('.prop-text')[i];
      if(p && field){
        set(field,'strong','Офіційне спростування · '+(p.source_name || p.platform));
        direct(field,excerpt(p)+' '+safeUrl(p.url));
      }
    }
    const crisis=crisisExamples(report.evidence);
    for(const [i,card] of [...doc.querySelectorAll('.crisis-card')].entries()){
      const p=items.get(crisis[i]);if(!p)continue;
      const literal=report.evidence.publicComplaints?.includes(p.id);
      set(card,'.crisis-quote',excerpt(literal?feedbackExample(p):p));set(card,'.crisis-platform-badge',p.platform);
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
      if(literal)set(card,'.crisis-card-head > span:nth-child(2)','Публічна скарга · позиція автора');
      else if(kind)set(card,'.crisis-card-head > span:nth-child(2)',kind);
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
    const labels={youtube:'YouTube',tiktok:'TikTok',vk:'VK',ok:'OK',rss:'RSS',website:'Сайти',mailru:'Mail.ru',rutube:'Rutube',whatsapp:'WhatsApp',max:'MAX',gdelt:'GDELT',wordpress:'WordPress'};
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
    set(doc,'.m-val',(partial && s.posts?'≥ ':'')+number(s.posts),1);
    const interactions=s.engagement ?? s.known_interactions;
    const lowerBound=partial || s.engagement==null;
    set(doc,'.m-val',interactions==null?REVIEW:(lowerBound?'≥ ':'')+number(interactions),2);
    set(doc,'.m-val',reportFlag(s,'criticism'),4);
    if(s.negative_media!=null)set(doc,'.m-val',s.negative_media,5);
    if(Number.isFinite(s.official_rebuttals))set(doc,'.m-val','Спростувань: '+s.official_rebuttals+(partial?' у вибірці':''),6);
    if(Number.isFinite(s.declaration_mentions))set(doc,'.m-val','Публікацій: '+s.declaration_mentions+(partial?' у вибірці':''),7);
    set(doc,'.m-val',percent(s.negative_percent),3);

    set(doc,'table.nt thead th:nth-child(3)',period);
  }
  // Use the same evidence in the preview, printed copy and approved document.
  if(template==='daily'){
    if(!s.sentiment_classified){
      const known=Number.isInteger(s.sentiment_not_applicable) && Number.isInteger(s.sentiment_unknown);
      const status=s.assessed && known
        ? `не застосовується до ДСНС: ${s.sentiment_not_applicable}; невизначено: ${s.sentiment_unknown}; не оцінено: ${s.posts-s.assessed}`
        : 'без оцінок';
      for(const field of doc.querySelectorAll('.sent-lbl'))direct(field,field.textContent.replace(REVIEW+' '+REVIEW,REVIEW+' '+status));
      for(const field of [...doc.querySelectorAll('.card-val')].slice(1,3))if(field.dataset.review==='true'){
        direct(field,'Без оцінки');field.dataset.review='true';
      }
    }
    for(const card of doc.querySelectorAll('.sm-platform-card')){
      const total=card.querySelector('.sm-total');
      if(total.dataset.review==='true')direct(total,'Публікацій: 0'+(partial?' у вибірці':''));
    }
    completeDaily(doc,report,items,analysis);
  }else if(doc.body?.querySelectorAll)completeWeekly(doc,report,items,analysis);
  return doc;
}

// Finish generated cards only. Keep template nodes and their stable editor
// positions, including the unused examples, out of the printed layout.
function completeDaily(doc,report,items,analysis){
  if(!doc.body?.querySelectorAll)return;
  const s=report.statistics, e=report.evidence, total=s.posts, classified=s.sentiment_classified||0;
  const list=(root,selector)=>[...root.querySelectorAll(selector)];
  const hide=el=>{if(el){el.hidden=true;el.style.display='none';}};
  const omit=(root,selector)=>list(root,selector).forEach(hide);
  const reason=(el,value)=>{
    if(!el)return;
    direct(el,value);
    el.dataset.review='true';
  };
  const missing=(root,selector,value)=>{
    for(const el of list(root,selector))if(el.dataset.review==='true')reason(el,value);
  };
  const compact=(selector,count)=>{
    const all=list(doc,selector);
    all.slice(Math.max(1,count)).forEach(hide);
    return all[0];
  };
  const scope=report.coverage==='partial'?'У завантаженій вибірці':'В опрацьованих публікаціях';
  const cards=list(doc,'.card-val');
  if(cards[0]?.dataset.review==='true')reason(cards[0],'ЗМІ ще не визначено');
  if(cards[3]?.dataset.review==='true')reason(cards[3],total?'Джерела не подали охоплення':'Без публікацій');
  for(const card of cards)if(card.dataset.review==='true')card.style.fontSize='14px';

  omit(doc,'.post-img-placeholder,.inno-flag,.partner-flag,.factcheck-icon,.factcheck strong:not(:first-child),.enemy-head-icon');
  for(const card of list(doc,'.post-card')){
    if(card.hidden){hide(card);continue;}
    if(card.querySelector('.post-text').dataset.review==='true'){
      omit(card,'.post-card-top,.post-footer');
      reason(card.querySelector('.post-text'),total?'Немає текстів для тематичного добору.':'У вибраному періоді публікацій не виявлено.');
    }
    missing(card,'.post-title','Тему не встановлено');
    missing(card,'.post-footer span:last-child','Без посилання');
    missing(card,'.post-date','Час не вказано');
  }
  const people=(report.speakers||[]).filter(p=>/ДСНС/iu.test(p.role));
  const firstRow=compact('.spk-rating tbody tr',people.length);
  const firstSpeaker=compact('.spk-card',people.length);
  if(!people.length){
    omit(firstRow,'.rank,td:nth-child(n+3)');
    firstRow.cells[1].colSpan=5;
    reason(firstRow.querySelector('strong'),scope+' не виявлено імен спікерів разом із посадою в ДСНС.');
    omit(firstSpeaker,'.spk-avatar,.spk-pos,.spk-count,.spk-card-body');
    reason(firstSpeaker.querySelector('.spk-name'),'Виступи без підтвердженого авторства не включено до рейтингу.');
  }
  for(const row of list(doc,'.spk-rating tbody tr').slice(0,people.length))
    direct(row.cells[4],'');
  for(const card of list(doc,'.spk-card').slice(0,people.length)){
    for(const li of list(card,'.spk-theses li'))if(li.dataset.review==='true')hide(li);
  }
  for(const group of list(doc,'.spk-sources,.partner-sources')){
    const rows=list(group,'li'),linked=group.querySelector('a[href]');
    for(const li of rows)if(!li.querySelector('a[href]'))hide(li);
    if(!linked)hide(group.closest('.spk-row,.partner-row'));
  }

  for(const [i,col] of list(doc,'.pn-col').entries()){
    const ids=dailyMentions(e,i);
    const examples=list(col,'.pn-card');
    examples.slice(Math.max(1,ids.length)).forEach(hide);
    if(!ids.length){
      const first=examples[0];
      reason(first.querySelector('.pn-card-title'),classified?
        (i?'Негативних':'Позитивних')+' згадок не виявлено. Кількість дописів із визначеною тональністю — '+classified+'.':
        'Тональність щодо ДСНС поки не визначено.');
      omit(first,'.pn-card-footer,.pn-card-text');
    }
  }
  const flags=[['critical','Критичні'],['complaint','Скарги'],['resonance','Резонанс']];
  if(flags.some(([key])=>s.flag_coverage?.[key]===0)){
    const measured=flags.filter(([key])=>s.flag_coverage[key]>0);
    const lines=measured.map(([key,label])=>label+' — '+reportFlag(s,key==='complaint'?'complaints':key,key));
    lines.push('Без оцінки — '+flags.filter(([key])=>!s.flag_coverage[key]).map(([,label])=>label.toLowerCase()).join(', '));
    direct(doc.querySelector('.pn-priority'),lines.join('. ')+'. ');
  }

  const firstInnovation=compact('.inno-card',e.innovation.length);
  if(!e.innovation.length){
    reason(doc.querySelector('.inno-summary'),scope+' не знайдено підтверджених прикладів рятувальних технологій.');
    reason(firstInnovation.querySelector('.inno-title'),'Заплановані випробування та непідтверджені повідомлення не враховано.');
    omit(firstInnovation,'.inno-country,.inno-card-body,.inno-card-footer');
  }
  for(const [i,card] of list(doc,'.inno-card').slice(0,e.innovation.length).entries()){
    const post=items.get(e.innovation[i]),quote=post&&innovationQuote(post);
    const task=list(card,'.inno-row-content')[1];
    if(task.dataset.review==='true' && /(?:до|для) гасіння|вогонь гасили/iu.test(quote||''))direct(task,' Гасіння пожежі.');
    if(task.dataset.review==='true' && quote){
      if(/odnaleźć zaginion|namierzyli .{0,60}zaginion/iu.test(quote))direct(task,' Пошук зниклої людини.');
      else if(/(?:інформує|попереджає|сповіщає) про .{0,50}(?:погодні|метеорологічні) явища/iu.test(quote))
        direct(task,' Попередження про небезпечні погодні явища.');
      else if(/тепловіз/iu.test(quote) && /(?:обстежили|перевірили) (?:будинок|будівл|приміщення)/iu.test(quote))
        direct(task,' Тепловізійне обстеження будівлі.');
      else if(/тепловіз/iu.test(quote) && /(?:знайшли|врятували) .{0,24}(?:люд|чоловіка|жінку|дитину|дітей)/iu.test(quote))
        direct(task,' Пошук людей.');
    }
    missing(card,'.inno-row-content',' Джерело не уточнює завдання.');
    missing(card,'.inno-dsns',' Окремої оцінки впровадження в ДСНС у повідомленні не наведено.');
    const use=card.querySelector('.inno-dsns');
    use.prepend(use.querySelector('strong'));
    if(card.querySelector('.inno-country').dataset.review==='true')hide(card.querySelector('.inno-country'));
  }

  const summary=compact('.partner-sum-card',e.partners.length);
  const partner=compact('.partner-card',e.partners.length);
  if(!e.partners.length){
    hide(summary.querySelector('.partner-sum-donor'));
    reason(summary.querySelector('.partner-sum-what'),scope+' не знайдено підтвердженої передачі допомоги.');
    reason(partner.querySelector('.partner-donor-name'),'До переліку постачань входять лише повідомлення про завершені передачі.');
    omit(partner,'.partner-org,.partner-card-body');
  }
  for(const [i,card] of list(doc,'.partner-card').slice(0,e.partners.length).entries()){
    const post=items.get(e.partners[i]);
    const donor='Донора не названо';
    missing(card,'.partner-donor-name',donor);
    missing(list(doc,'.partner-sum-card')[i],'.partner-sum-donor',donor);
    const rows=list(card,'.partner-row-val');
    if(rows[0].dataset.review==='true')reason(rows[0],'Переліку допомоги в повідомленні немає.');
    if(rows[1].dataset.review==='true')reason(rows[1],'Одержувача не названо.');
    if(post && card.querySelector('.partner-org').dataset.review==='true'){
      const published=date(post.published_at||post.publishedAt);
      direct(card.querySelector('.partner-org'),[post.source_name||post.platform,published!==REVIEW&&published].filter(Boolean).join(' · '));
    }
    const check=card.querySelector('.factcheck');
    check.style.cssText='background:#f7fafc;border-color:#cbd5e0;color:#475569';
    const note=check.querySelector('span:last-child');
    reason(note,' Окремої незалежної перевірки в архіві не зафіксовано.');
    note.prepend(note.querySelector('strong'));
  }

  // A civil emergency bulletin alone does not establish wartime context.
  const response=(e.civilResponse||[]).map(id=>items.get(id)).filter(Boolean);
  const context=compact('.enemy-card',response.length);
  if(!response.length){
    omit(context,'.enemy-location,.enemy-card-body');
    reason(context.querySelector('.enemy-event-title'),scope+' не знайдено повідомлень служб про допомогу цивільним унаслідок воєнних дій.');
  }
  for(const [i,card] of list(doc,'.enemy-card').slice(0,response.length).entries()){
    const p=response[i];
    set(card,'.enemy-event-title',text(p.source_name)||p.platform);
    set(card,'.enemy-location',date(p.published_at||p.publishedAt));
    set(card,'.enemy-row-val',excerpt(p),0);
    omit(card,'.enemy-row:nth-child(2),.enemy-narrative');
    sourceLink(card,'.enemy-source a',p);
  }
  const civil=compact('.civil-list li',e.civilEmergencies?.length||0);
  if(!e.civilEmergencies?.length){
    omit(civil,'a,strong');
    reason(civil,scope+' немає відповідних повідомлень цивільних служб про надзвичайні ситуації.');
  }else for(const li of list(doc,'.civil-list li').slice(0,e.civilEmergencies.length))hide(li.querySelector('strong'));
  const prop=compact('.prop-card',e.officialCorrections?.length||0);
  if(!e.officialCorrections?.length){
    omit(prop,'.prop-num,strong');
    reason(prop.querySelector('.prop-text'),scope+' не виявлено офіційних спростувань щодо ДСНС, які вказують на поширення дезінформації ворожими медіа.');
  }
  for(const card of list(doc,'.sm-platform-card')){
    const absent=list(card,'.sm-stat-row').filter(row=>row.querySelector('.sm-stat-val').dataset.review==='true');
    const sum=card.querySelector('.sm-total');
    if(absent.length){
      const labels=absent.map(row=>row.querySelector('.sm-stat-lbl').textContent.toLowerCase());
      absent.forEach(hide);
      if(absent.length===list(card,'.sm-stat-row').length)omit(card,'.sm-platform-body');
      if(!/^Публікацій: 0(?:\s|$)/u.test(sum.textContent))
        reason(sum,sum.textContent+' · Джерела не надали такі показники — '+labels.join(', ')+'.');
    }
  }
  const crisis=crisisExamples(e);
  const firstCrisis=compact('.crisis-card',crisis.length);
  if(!crisis.length){
    omit(firstCrisis,'.crisis-card-head,.crisis-meta');
    reason(firstCrisis.querySelector('.crisis-quote'),'Критичні повідомлення та скарги не підтверджено. Оцінок критичності — '+
      (s.flag_coverage?.critical??0)+' із '+total+'. Оцінок скарг — '+(s.flag_coverage?.complaint??0)+' із '+total+'.');
  }
  for(const card of list(doc,'.crisis-card').slice(0,crisis.length)){
    missing(card,'.crisis-level','Ризик не оцінено');
    missing(card,'.crisis-reactions','Джерело не подало показників взаємодії');
    missing(card,'.crisis-meta span:first-child','Джерело не вказано');
    missing(card,'.crisis-meta span:nth-child(2)','Час не вказано');
    missing(card,'.crisis-meta span:nth-child(3)','Авторство не встановлено');
    missing(card,'.crisis-card-head > span:nth-child(2)','Публікацію позначено для перевірки');
  }
  missing(doc,'a:not([href])','Без посилання на оригінал');
}

// Only use IDs and aggregates selected for this report. The items map can
// also contain publications outside the selected period or feed.
function completeWeekly(doc,report,items,analysis){
  const s=report.statistics, evidence=report.evidence, partial=report.coverage==='partial';
  const count=s.posts, assessed=s.assessed||0, classified=s.sentiment_classified||0;
  const scope=partial?'у завантаженій вибірці':'за звітний період';
  const unavailable=(el,value)=>{
    if(!el)return;
    direct(el,value);
    el.dataset.review='true';
  };
  const hide=el=>{if(el)el.style.display='none';};
  const posts=ids=>[...new Set(ids||[])].map(id=>items.get(id)).filter(p=>p && !p.sample);
  const stamp=p=>date(p.published_at||p.publishedAt);
  const cite=(p,withDate=true)=>{
    const quote=excerpt(p);
    return [quote===REVIEW?'Текст публікації не передано':quote,withDate && stamp(p)!==REVIEW && stamp(p),
      text(p.source_name)||text(p.sourceName)||p.platform,safeUrl(p.url)].filter(Boolean).join(' · ');
  };
  const rows=(elements,examples,empty)=>{
    [...elements].forEach((el,i)=>{
      if(examples[i])direct(el,cite(examples[i]));
      else if(i===0)unavailable(el,empty);
      else hide(el);
    });
  };

  const values=doc.querySelectorAll('.m-val');
  const reasons=[s.topic_count?'Тем у добірці — '+s.topic_count:'Тем не виділено','Кількість не передано','Без метрик','Без оцінки','Без оцінки',
    s.media_articles?'ЗМІ без оцінки':'ЗМІ не виявлено','Спростування не перевірено','Згадки не перевірено'];
  for(const [i,el] of [...values].entries())if(el.dataset.review==='true')unavailable(el,reasons[i]);
  const notes=[coverageLine(s),`Оцінки TypeSafe ${scope} — ${assessed} із ${count}.`,
    'ARGUS підраховує теми публікацій. Кількість окремих подій не встановлено.'];
  if(classified)notes.push('Позитивних — '+s.positive+', нейтральних — '+s.neutral+', негативних — '+s.negative+'.');
  if(s.engagement==null)notes.push(s.known_interactions!=null?'Залучення враховує тільки доступні реакції та коментарі.':'Кількість реакцій і коментарів невідома.');
  if(Number.isFinite(s.media_articles) && Number.isFinite(s.media_mentions_lower_bound))notes.push(`Матеріалів ЗМІ в архіві — ${s.media_articles}. Зі згадками ДСНС — ${s.media_mentions_lower_bound}.`);
  set(doc,'.fn',notes.join(' '));

  for(const [i,table] of [...doc.querySelectorAll('table.nt')].entries()){
    const tone=i?'negative':'positive', entries=report.narratives?.[tone]||[];
    const list=entries.filter(entry=>items.has(entry.post_id));
    // A literal public statement is an example, not an additional rating.
    const slots=[...table.querySelectorAll('tbody tr')];
    const examples=posts(i?evidence.publicComplaints:evidence.publicThanks)
      .filter(p=>!list.some(entry=>entry.post_id===p.id))
      .slice(0,Math.max(0,slots.length-list.length));
    for(const [j,tr] of slots.entries()){
      const entry=list[j], cells=tr.querySelectorAll('td');
      const example=examples[j-list.length];
      if(example){
        direct(cells[0],(i?'Публічна скарга · позиція автора':'Публічна подяка')+' · '+cite(feedbackExample(example)));
        direct(cells[1],'Окремий приклад');
        direct(cells[2],'1');
        continue;
      }
      if(!entry){
        if(j){hide(tr);continue;}
        const label=i?'негативною':'позитивною';
        unavailable(cells[0],classified
          ?(s[tone]?`Публікацій з ${label} оцінкою ДСНС — ${s[tone]}. Теми цих матеріалів не визначено.`
            :`Матеріалів з ${label} оцінкою ДСНС не виявлено. Кількість публікацій із визначеною тональністю — ${classified}.`)
          :`Тональність щодо ДСНС не визначено для жодної публікації ${scope}.`);
        cells[0].colSpan=3;hide(cells[1]);hide(cells[2]);continue;
      }
      direct(cells[0],(topicLabels[entry.topic]||'Тему не визначено')+' · '+cite(items.get(entry.post_id)));
      if(partial)unavailable(cells[1],'Вибірка неповна');
      else direct(cells[1],new Intl.NumberFormat('uk-UA',{maximumFractionDigits:2}).format(entry.count/7)+' публ./добу');
      direct(cells[2],(partial?'≥ ':'')+entry.count);
    }
    const foot=table.nextElementSibling;
    if(foot?.matches('.nt-foot')){
      if(examples.length)direct(foot,(i?'Скарга сама по собі не свідчить про деструктивний наратив. ':'')+
        'Окремі приклади наведено за текстами публікацій. Вони не змінюють статистику тональності TypeSafe.');
      else if(list.length)direct(foot,'Групування за темою й тональністю публікацій. Встановлення наративу потребує окремого аналізу.');
      else hide(foot);
    }
  }

  // Template slots have different numbers of date headings and examples.
  // Keep each date with its own source, including consecutive bullet points.
  const roles={'міністр':'міністр внутрішніх справ','державний секретар':'державний секретар мвс',
    'заступник міністра':'заступник міністра внутрішніх справ'};
  const available=[...(report.speakers||[])], shown=new Set(), unquoted=new Map();
  // The first deputy card holds one line and no metrics. Assign the most
  // cited deputies to the largest existing slots without moving any nodes.
  const people=[...doc.querySelectorAll('.person')];
  const deputy=person=>person.querySelector('.p-name').dataset.office.toLocaleLowerCase('uk')==='заступник міністра';
  const capacity=person=>person.querySelectorAll('.p-body .bi').length*2+Number(!!person.querySelector('.p-stat'));
  const deputies=people.filter(deputy).sort((a,b)=>capacity(b)-capacity(a));
  for(const slot of people){
    const person=deputy(slot)?deputies.shift():slot;
    const field=person.querySelector('.p-name'), office=field.dataset.office;
    const name=office.toLocaleLowerCase('uk'), role=roles[name]||name;
    const index=available.findIndex(a=>{
      const reported=a.role.toLocaleLowerCase('uk').replace(/^заступниця /u,'заступник ');
      return reported===role || (role==='голова нпу' && /^(?:т\.)?в\.о\. голови нпу$/u.test(reported));
    });
    if(index<0 && shown.has(role)){hide(person);continue;}
    shown.add(role);
    const speaker=index<0?null:available.splice(index,1)[0], examples=posts(speaker?.ids);
    const reported=speaker?.role.toLocaleLowerCase('uk');
    const title=reported==='т.в.о. голови нпу'?'Т.в.о. голови НПУ':reported==='в.о. голови нпу'?'В.о. голови НПУ':
      reported?.startsWith('заступниця ')?'Заступниця міністра':office;
    direct(field,speaker?title+' · '+speaker.name:office);
    const stats=person.querySelectorAll('.val');
    if(!speaker){
      const page=person.closest('.page');
      const grouped=unquoted.get(page);
      if(grouped){
        direct(grouped,grouped.textContent+' · '+office);
        hide(person);continue;
      }
      unquoted.set(page,field);
      for(const stat of person.querySelectorAll('.p-stat'))hide(stat);
    }else{
      direct(stats[0],(partial?'≥ ':'')+speaker.count);
      if(Number.isFinite(speaker.reach_lower_bound))direct(stats[1],'≥ '+speaker.reach_lower_bound);
      else unavailable(stats[1],'Джерело не вказало');
    }
    for(const [i,line] of [...person.querySelectorAll('.p-body .bi')].entries()){
      const p=examples[i], header=line.previousElementSibling;
      const hasDate=header?.matches('.dh');
      if(hasDate){
        if(p && stamp(p)!==REVIEW)direct(header,stamp(p));
        else hide(header);
      }
      if(p)direct(line,cite(p,!hasDate));
      else if(!i)unavailable(line,`У публікаціях ${scope} не знайдено прямої заяви з іменем і посадою.`);
      else hide(line);
    }
  }

  const highlights=posts([...(evidence.top||[]),...(evidence.critical||[]),
    ...(report.daily_topics||[]).map(t=>t.post_id),...(evidence.partners||[]),...(evidence.innovation||[]),
    ...(report.recent||[])]).filter(p=>assessment(analysis,p.id)?.relevance?.value!==false);
  for(const [i,el] of [...doc.querySelectorAll('.ev')].entries()){
    if(highlights[i])direct(el.lastElementChild,cite(highlights[i]));
    else if(!i)unavailable(el.lastElementChild,`Повідомлень для огляду ${scope} не виявлено.`);
    else hide(el);
  }
  const risks=posts(evidence.reputationRisks);
  for(const p of posts(evidence.publicComplaints)){
    if(!risks.some(r=>r.id===p.id))risks.push(feedbackExample(p));
  }
  rows(doc.querySelectorAll('.ri'),risks,classified
    ?`Ознак репутаційного ризику за критеріями звіту не виявлено. Кількість публікацій із визначеною тональністю щодо ДСНС — ${classified}.`
    :`Для визначення репутаційного ризику бракує оцінок тональності щодо ДСНС. Оцінено ${assessed} із ${count}.`);

  const [video,tone]=doc.querySelectorAll('.page:last-of-type .txt');
  const total=report.platforms?.find(p=>p.platform==='youtube')?.posts||0;
  const views=report.platform_metrics?.youtube?.views;
  const summary=[`Публікацій YouTube ${scope} — ${total}.`];
  if(s.video_channels?.length)summary.push('За кількістю публікацій лідирують '+s.video_channels.join(', ')+'.');
  if(views?.known)summary.push(`За ${views.known} із ${total} відео зафіксовано ${views.total} переглядів.`);
  summary.push('Архів не містить окремого обліку телеефірів.');
  direct(video,summary.join(' '));
  const v=s.video_sentiment, rated=v?v.positive+v.neutral+v.negative:0;
  if(rated){
    const counts=`Тональність щодо ДСНС визначено для ${rated} із ${total} відео. Позитивних — ${v.positive}, нейтральних — ${v.neutral}, негативних — ${v.negative}.`;
    direct(tone,[counts,...posts(evidence.negativeVideos).map(p=>cite(p))].join(' '));
  }else if(total)unavailable(tone,`Для ${total} відео тональність щодо ДСНС не визначено.`);
  else hide(tone);
  const letters=doc.querySelector('.box-hd.yel')?.parentElement;
  if(letters)rows(letters.querySelectorAll('.bi'),posts(evidence.correspondence).map(p=>{
    const quote=correspondenceQuote(p);
    return quote?{...p,reportExcerpt:quote}:p;
  }),
    `У відкритих публікаціях ${scope} згадок про звернення чи запити до ДСНС не знайдено. Внутрішнє листування до архіву не входить.`);
  const attention=doc.querySelector('.box-hd.red')?.parentElement.querySelector('.bi');
  const flags=[['Скарги','complaints','complaint'],['Критичні повідомлення','critical','critical'],['Резонанс','resonance','resonance']];
  const indicators=flags.map(([label,key,field])=>{
    const value=s[key]==null?REVIEW:reportFlag(s,key,field);
    return label+' — '+(value===REVIEW?'ознаку не оцінено':value)+'.';
  });
  const [example]=posts([...(evidence.complaints||[]),...(evidence.critical||[]),...(evidence.resonance||[])]);
  if(example)indicators.push(cite(example));
  else {
    const [complaint]=posts(evidence.publicComplaints);
    if(complaint)indicators.push('Публічна скарга за текстом джерела. '+cite(feedbackExample(complaint)));
  }
  direct(attention,indicators.join(' '));
  if(attention && flags.some(([,key])=>s[key]==null))attention.dataset.review='true';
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
  const refreshInputs=(ready,cutoff)=>{
    if(!ready || ready.completeAt<cutoff.getTime())return null;
    const prior=generated.inputs, next=ready.snapshot, before=prior.snapshot;
    if(next===before && ready.analysis===prior.analysis)return null;
    if(before.partial || before.live_degraded)return ready;
    const sequence=s=>s.liveSequence || s.live_checkpoint?.last || 0;
    if(sequence(next)<sequence(before))return null;
    if(next!==before){
      if(!generated.changes.has(next))
        generated.changes.set(next,changedWindow(generated.recent.items,reportWindow(next,cutoff).items));
      if(generated.changes.get(next))return ready; // Use ratings verified for this snapshot only.
    }
    return freshScores(ready,cutoff)?ready:null;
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
      const incomplete=()=>!!active && !active.manual && !!(active.interim || active.snapshot.partial ||
        active.snapshot.live_degraded || active.report.coverage==='partial');
      const updateActions=()=>{
        const pending=!ready || !active || incomplete();
        approve.disabled=pending || (active.manual && !active.edited);
        print.disabled=pending;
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
        ready=!!active;editState();updateActions();approve.textContent=active?.status==='approved'?'Завантажити затверджену довідку':'Затвердити та завантажити';
        doc.addEventListener('input',event=>{
          const field=event.target;
          if(!editable || !field.dataset.reportField)return;
          field.dataset.review=String(!field.textContent.trim()||field.textContent.trim()===REVIEW);
          if(active){editRevision++;active.edited=true;updateActions();capture();}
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
        const revision=editRevision,now=resumeCutoff || new Date(),initialComplete=completeInput;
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
            generated={inputs,recent,changes:new WeakMap(),summary,interim,scoreRevision:reportScoreRevision(inputs,now),
              sourceRevision:reportSourceRevision(sources)};
            userDraft=false;showGenerated(period,next);
            if(!fromWorkspace && (inputs.snapshot.partial || inputs.snapshot.live_degraded ||
                (completeInput && completeInput!==initialComplete && completeInput.snapshot!==inputs.snapshot)))resumeFromWorkspace?.();
          };
          // A timed-out replay can fail before the workspace's next refresh
          // succeeds. Upgrade this untouched draft from that verified result,
          // keeping its original period cutoff and the selected template.
          resumeFromWorkspace=()=>{
            const ready=completeInput;
            if(!valid() || !generated || generated.summary.daily.report.generated_at!==now.toISOString())return;
            const prior=generated;
            const upgrade=refreshInputs(ready,now);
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
              present(docs,{...upgrade,commentEvidence:generated.inputs.commentEvidence},false,true);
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
        active={report:saved?.report||report,snapshot:inputs.snapshot,interim:generated.interim,digest,status:saved?.status||'draft'};
        activeKey=key;
        show(new DOMParser().parseFromString(html,'text/html'),seq);
        markPeriod(name);
        notice.textContent=generated.interim?'Часткова довідка. Завантажуємо повний архів…':inputs.warning||(inputs.analysis?.incomplete?'Завантажено частину перевірених оцінок.':'');
        if(incomplete())notice.textContent+=(notice.textContent?' ':'')+'Друк і затвердження стануть доступні після завантаження повного архіву.';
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
      const print=button(tools,'Друк',()=>{if(ready && !incomplete())frame.contentWindow.print();});
      const approve=button(tools,'Затвердити та завантажити',()=>{
        if(!active||!ready||incomplete())return;
        const doc=frame.contentDocument;
        // Approval records review of the complete draft, including visibly
        // unresolved fields; no AI inference is promoted to a verified fact.
        editRevision++;userDraft=true;active.status='approved';editable=false;editState();capture();
        const sourceIds=new Set([...Object.values(active.report.evidence).flat(),...(active.report.topics||[]).map(t=>t.post_id),...(active.report.daily_topics||[]).map(t=>t.post_id),...(active.report.speakers||[]).flatMap(s=>s.ids),...Object.values(active.report.narratives||{}).flat().map(t=>t.post_id),...(active.report.recent||[])]);
        const artifact={format:'argus-reviewed-report-v1',status:'approved',approved_at:new Date().toISOString(),
          snapshot_sha256:active.digest,report:active.report,html:doc.documentElement.outerHTML,
          sources:uniqueArchivePosts(active.snapshot.items).filter(p=>sourceIds.has(p.id))
            .map(p=>({id:p.id,url:safeUrl(p.url),published_at:p.published_at,text:p.text})),
          unresolved_fields:[...doc.querySelectorAll('[data-review="true"]')].filter(e=>!e.closest('[hidden]') && e.getClientRects().length).map(e=>e.dataset.reportField||e.className)};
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
          if(generated.sourceRevision===reportSourceRevision(reportSources()) && !refreshInputs(completeInput,cutoff))return;
          void generate(cutoff);
        };
        resumeFromWorkspace();
      }
    }
  };
}
