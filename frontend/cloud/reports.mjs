import {topicLabels} from './analysis.mjs';
import {archiveReport} from './archive-report.mjs';
const REVIEW = 'Не підтверджено*';
const PERIODS = Object.freeze({daily:'24h',zvit:'7d'});
const text = value => typeof value === 'string' ? value : '';
const safeUrl = value => {try {const u=new URL(value);return ['https:','http:'].includes(u.protocol)?u.href:'';}catch{return '';}};
const date = value => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'}) : REVIEW;
const number = value => Number.isFinite(value) ? String(value) : REVIEW;
const staticDaily = '.doc-title,.doc-org,.sec-title,.card-lbl,.top5-label,.post-num,thead th,.rank,.spk-row-lbl,.pn-head,.pn-head-icon,.inno-row-icon,.inno-row-lbl,.partner-row-lbl,.enemy-sec-title,.enemy-row-icon,.enemy-row-lbl,.prop-num,.sm-platform-head,.sm-stat-lbl';
const staticZvit = '.ph-dept,.ph-sub,.ph-title,.ph-num,.sec,.m-lbl,.nt-hd,thead th,.lbl,.ev-n,.risk-hd,.box-hd';

// Reload through the authenticated Drive client independently of feed progress UI.
export function workspaceReportInputs(drive, onUnauthorized) {
  return async () => {
    try {
      const snapshot = await drive.readArchive();
      try {
        return {snapshot, analysis:await drive.readAnalysis(snapshot)};
      } catch (error) {
        if (error.status === 401) throw error;
        return {snapshot, analysis:null, warning:'Оцінки TypeSafe не вдалося прочитати. Довідку сформовано за архівом.'};
      }
    } catch (error) {
      if (error.status === 401) onUnauthorized(error);
      throw error;
    }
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
  // The original Zvit footer attributes data to YouScan; this is a data-source
  // field, not a heading. Never misattribute ARGUS statistics to another system.
  set(doc,'.fn','*За даними архіву ARGUS. Оцінки TypeSafe AI потребують перевірки.');
  set(doc,'.nt-foot','Наративне кодування та середні показники потребують окремої перевірки.');
  return doc;
}
function direct(el,value) {
  if (!el) return;
  const nodes=[...el.childNodes].filter(n=>n.nodeType===3);
  if (nodes.length) {nodes[0].textContent=String(value);for(const n of nodes.slice(1)) n.textContent='';}
  else el.append(el.ownerDocument.createTextNode(String(value)));
  if (!el.children.length) el.dataset.reportField ||= 'value-'+Math.random().toString(36).slice(2);
  el.dataset.review=String(String(value).includes(REVIEW)||String(value).includes('перевірити'));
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
  const value=(text(post?.text)||text(post?.content)||text(post?.title)).trim();
  return value ? 'У джерелі: «'+value.slice(0,360)+(value.length>360?'…':'')+'»' : REVIEW;
}
function fillCards(doc,selector,ids,items,fields) {
  [...doc.querySelectorAll(selector)].forEach((card,i)=>{
    const post=items.get(ids[i]);if(!post)return;
    for(const [target,kind] of Object.entries(fields)) set(card,target,kind==='date'?date(post.published_at):kind==='source'?(text(post.source_name)||REVIEW):excerpt(post));
    sourceLink(card,'a',post);
  });
}
export function fillReport(doc,template,report,snapshot) {
  cleanTemplate(doc,template);
  const s=report.statistics, items=new Map(snapshot.items.map(p=>[p.id,p]));
  const percent = value => value == null ? REVIEW : `${value}%`;
  const period=(report.filters.start==null?'Увесь архів':date(new Date(report.filters.start*1000).toISOString()))+' — '+date(new Date(report.filters.end*1000).toISOString());
  if(template==='daily') {
    set(doc,'.doc-date','Період: '+period+' | Підготовлено: '+date(report.generated_at)+' | * — перевірити');
    // Count explicit DSNS mentions in archived media publications, not all posts.
    set(doc,'.card-val',number(s.media_mentions),0);
    const candidates=report.candidates||{};
    const innovationIds=[...new Set([...report.evidence.innovation,...(candidates.innovation||[])])];
    const partnerIds=[...new Set([...report.evidence.partners,...(candidates.partners||[])])];
    set(doc,'.card-val',percent(s.positive_neutral_percent),1);
    set(doc,'.card-val',percent(s.negative_percent),2);
    const fallback=[...new Set([...(report.relevant_recent||[]),...(report.recent||[])])].filter(id=>!report.topics?.some(t=>t.post_id===id));
    const recent=fallback.length>0 && (report.topics?.length||0)<5;
    [...doc.querySelectorAll('.post-card')].forEach((card,i)=>{
      const topic=report.topics?.[i], p=items.get(topic?.post_id||fallback[i-(report.topics?.length||0)]);if(!p)return;
      set(card,'.post-title',!topic?('Без оцінки теми: '+(text(p.title)||'публікація архіву')):(topicLabels[topic.topic] || REVIEW));
      set(card,'.post-text',excerpt(p));set(card,'.post-source',text(p.source_name)||p.platform);
      set(card,'.post-date',date(p.published_at));set(card,'.post-mentions',!topic?p.platform:topic.count+' публікацій');
      set(card,'.post-footer span:last-child',safeUrl(p.url)?new URL(p.url).hostname:REVIEW);
      const source=card.querySelector('.post-footer span:last-child');if(source)source.title=safeUrl(p.url);
    });
    // The archive can establish literal role mentions, not the identity or
    // exact words of a speaker. Keep those fields unresolved.
    const speakers=[['rescue','Голова ДСНС'],['spokesperson','Речник ДСНС']].map(([key,label])=>({label,...report.roles?.[key]})).filter(r=>r.count).sort((a,b)=>b.count-a.count);
    [...doc.querySelectorAll('.spk-rating tbody tr')].forEach((row,i)=>{
      const role=speakers[i];if(!role)return;
      const cells=row.querySelectorAll('td');direct(cells[2],role.label+' (згадки посади)');
      direct(cells[3],role.count);
      const bar=row.querySelector('.spk-bar');if(bar)bar.style.width=(100*role.count/speakers[0].count)+'%';
    });
    [...doc.querySelectorAll('.spk-card')].forEach((card,i)=>{
      const role=speakers[i];if(!role)return;
      set(card,'.spk-pos',role.label);set(card,'.spk-count',role.count+' публікацій зі згадкою посади');
      const p=items.get(role.ids[0]);if(p)set(card,'.spk-row-val','Згадка посади, а не підтверджений виступ: '+excerpt(p));
      [...card.querySelectorAll('.spk-sources a')].forEach((a,j)=>{const post=items.get(role.ids[j]);if(post)sourceLink(a.parentElement,'a',post);});
    });
    const columns=doc.querySelectorAll('.pn-col');
    for(const [i,key] of [[0,'positive'],[1,'negative']]) if(columns[i]) fillCards(columns[i],'.pn-card',report.evidence[key],items,{'.pn-card-title':'excerpt','.pn-card-text':'excerpt','.pn-date':'date'});
    const candidateLabel=(id,verified)=>verified.includes(id)?'Оцінено TypeSafe: ':'Кандидат за текстовим збігом; перевірити: ';
    [...doc.querySelectorAll('.inno-card')].forEach((card,i)=>{
      const id=innovationIds[i],p=items.get(id);if(!p)return;
      set(card,'.inno-title',candidateLabel(id,report.evidence.innovation)+(text(p.title)||'Матеріал про технології'));
      set(card,'.inno-country',text(p.source_name)||p.platform);
      set(card,'.inno-row-content',excerpt(p)+' · '+safeUrl(p.url),0);
      sourceLink(card,'a',p);
    });
    const innovation=items.get(innovationIds[0]);
    set(doc,'.inno-summary',innovation?candidateLabel(innovationIds[0],report.evidence.innovation)+excerpt(innovation):'У вибірці немає оцінених або текстово відібраних матеріалів про рятувальні інновації.');
    [...doc.querySelectorAll('.partner-sum-card')].forEach((card,i)=>{
      const id=partnerIds[i],p=items.get(id);if(!p)return;
      set(card,'.partner-sum-donor','Джерело: '+(text(p.source_name)||p.platform));
      set(card,'.partner-sum-what',candidateLabel(id,report.evidence.partners)+excerpt(p));
    });
    [...doc.querySelectorAll('.partner-card')].forEach((card,i)=>{
      const id=partnerIds[i],p=items.get(id);if(!p)return;
      set(card,'.partner-org','Джерело: '+(text(p.source_name)||p.platform));
      set(card,'.partner-row-val',candidateLabel(id,report.evidence.partners)+excerpt(p),2);
      sourceLink(card,'a',p);
    });
    const crisis=[...new Set([...report.evidence.critical,...report.evidence.complaints])];
    fillCards(doc,'.crisis-card',crisis,items,{'.crisis-quote':'excerpt','.crisis-platform-badge':'source'});
    [...doc.querySelectorAll('.crisis-card')].forEach((card,i)=>{
      const p=items.get(crisis[i]),detail=report.risk_details?.[crisis[i]];if(!p)return;
      set(card,'.crisis-meta',[text(p.source_name),date(p.published_at),safeUrl(p.url)].filter(Boolean).join(' · '));
      if(detail){
        set(card,'.crisis-level',({high:'Високий',medium:'Середній',low:'Низький'})[detail.risk]||REVIEW);
        set(card,'.crisis-reactions','Реакції: '+number(detail.likes)+' · Коментарі: '+number(detail.comments));
      }
    });
    for(const [selector,platform,keys] of [
      ['.sm-tg','telegram',['likes','comments','views']],
      ['.sm-fb','facebook',['likes','comments','shares']],
      ['.sm-ig','instagram',['likes','comments',null]],
      ['.sm-tw','x',['likes','comments','shares']],
      ['.sm-th','threads',['likes','comments','shares']],
    ]){
      const card=doc.querySelector(selector)?.closest('.sm-platform-card');
      const row=report.platform_metrics?.[platform];
      if(!card||!row)continue;
      keys.forEach((key,i)=>{
        const stat=row[key];
        if(stat?.known) set(card,'.sm-stat-val',(stat.known<row.posts?'≥ ':'')+stat.total,i);
      });
      const partial=keys.filter(key=>['likes','comments','shares'].includes(key)).map(key=>row[key]).filter(stat=>stat?.known);
      if(partial.length)set(card,'.sm-total','Відомі взаємодії: ≥ '+partial.reduce((n,s)=>n+s.total,0));
    }
    set(doc,'.pn-priority',(recent?'Картки без оцінки теми показують останні публікації. ':'')+`Оцінено ${s.assessed} з ${s.posts} публікацій. `+(s.assessed?`Серед оцінених: критичні — ${s.critical}, скарги — ${s.complaints}, сигнали резонансу — ${s.resonance}.`:'Оцінок TypeSafe для цієї вибірки поки немає.'));
    for(const [i,key,label] of [[0,'positive','Позитивний'],[1,'neutral','Нейтральний'],[2,'negative','Негативний']])
      set(doc,'.sent-lbl',`${label} — ${s.sentiment_classified ? s[key]+' / '+s.sentiment_classified : REVIEW}`,i);
    for(const [selector,key] of [['.sent-pos','positive'],['.sent-neu','neutral'],['.sent-neg','negative']]){
      const bar=doc.querySelector(selector);
      if(bar&&s.sentiment_classified>0)bar.style.width=(100*s[key]/s.sentiment_classified)+'%';
    }
  } else {
    set(doc,'.ph-date',period+' | * — перевірити');
    set(doc,'.m-val',number(s.posts),1);set(doc,'.m-val',s.engagement==null?REVIEW:(s.engagement_complete<s.posts?'≥ ':'')+number(s.engagement),2);
    set(doc,'.m-val',percent(s.negative_percent),3);
    set(doc,'.m-val',s.assessed ? number(s.critical) : REVIEW,4);
    set(doc,'.m-val',s.sentiment_classified ? number(s.negative) : REVIEW,5);
    set(doc,'.fn','*Архів ARGUS. TypeSafe: '+s.assessed+' з '+s.posts+' публікацій. Залучення: відомі реакції та коментарі; повні метрики у '+(s.engagement_complete??0)+' з '+s.posts+'. Критика та негатив — серед оцінених.');
    // Topics are not narratives. Display assessed topic counts as explicitly
    // labelled proxies, leaving the narrative average unknown.
    [...doc.querySelectorAll('.nt')].forEach((table,i)=>{
      const key=i?'criticalNegative':'positive';
      const topics=(report.topic_sentiment||[]).filter(t=>t[key]>0).sort((a,b)=>b[key]-a[key]);
      [...table.querySelectorAll('tbody tr')].forEach((row,j)=>{
        const topic=topics[j];if(!topic)return;
        const cells=row.querySelectorAll('td');
        direct(cells[0],'Тема (не наратив): '+topicLabels[topic.topic]);
        direct(cells[2],topic[key]);
      });
    });
    set(doc,'.nt-foot','Наведено теми оцінених публікацій, не підтверджені наративи. Середні показники наративів не визначені.');
    const roleKeys=['minister','secretary',null,null,null,null,'police','guard','migration','border','rescue'];
    [...doc.querySelectorAll('.person')].forEach((card,i)=>{
      const role=report.roles?.[roleKeys[i]];if(!role?.count)return;
      set(card,'.val',role.count+' (згадки посади)',0);
      const dates=card.querySelectorAll('.dh');
      [...card.querySelectorAll('.p-body .bi')].forEach((field,j)=>{
        const p=items.get(role.ids[j]);if(!p)return;
        direct(field,'Згадка посади, не підтверджена участь: '+excerpt(p)+' · '+safeUrl(p.url));
        // The date is attached to each entry so multiple events under one
        // template date heading cannot acquire a false publication date.
        direct(field,date(p.published_at)+' · '+field.textContent);
      });
      for(const field of dates)direct(field,'Дати наведено біля матеріалів');
    });
    const highlights=[...new Set([...(report.evidence.top||[]),...(report.evidence.critical||[]),...(report.relevant_recent||[]),...(report.recent||[])])];
    [...doc.querySelectorAll('.ev > div:last-child')].forEach((el,i)=>{
      const p=items.get(highlights[i]);if(p)direct(el,[excerpt(p),date(p.published_at),safeUrl(p.url)].join(' · '));
    });
    const tv=(report.platforms||[]).find(p=>p.platform==='youtube');
    const descriptions=doc.querySelectorAll('.page:last-of-type .txt');
    if(descriptions[0])direct(descriptions[0],(tv?`У вибірці ${tv.posts} публікацій YouTube. `:'У вибірці немає публікацій YouTube. ')+'Кількість сюжетів та включень телеефіру не підтверджено.');
    if(descriptions[0] && report.candidates?.youtubePositive?.length)direct(descriptions[0],descriptions[0].textContent+' Позитивний матеріал: '+excerpt(items.get(report.candidates.youtubePositive[0]))+' · '+safeUrl(items.get(report.candidates.youtubePositive[0])?.url));
    if(descriptions[1] && report.candidates?.youtubeNegative?.length)direct(descriptions[1],'Негативний матеріал за TypeSafe: '+excerpt(items.get(report.candidates.youtubeNegative[0]))+' · '+safeUrl(items.get(report.candidates.youtubeNegative[0])?.url));
    const risks=[...new Set([...report.evidence.critical,...report.evidence.complaints])];
    [...doc.querySelectorAll('.ri')].forEach((el,i)=>{const p=items.get(risks[i]);if(p)direct(el,excerpt(p)+' '+safeUrl(p.url));});
  }
  return doc;
}

export function createReportsController(loadInputs) {
  let snapshot=null, analysis=null, session=0, mountedTitle, generated=null;
  const drafts=new Map();
  return {
    update(s,a) {snapshot=s;analysis=a;},
    isMounted() {return !!mountedTitle?.isConnected;},
    clear() {snapshot=null;analysis=null;generated=null;mountedTitle=null;drafts.clear();session++;},
    mount(main) {
      const current=session;
      const el=(tag,cls,value)=>{const e=document.createElement(tag);e.className=cls||'';if(value!=null)e.textContent=value;return e;};
      const title=el('h1','page-header__title','Аналітична довідка');main.append(title);mountedTitle=title;
      if(!snapshot) {main.append(el('p','empty-state','Увійдіть, щоб відкрити архів.'));return;}
      const grid=el('div','reports-one-click'), card=el('div','report-generation-actions');
      const preview=el('div','section-card'), header=el('div','report-preview-header'), tools=el('div','report-preview-header__toolbar');
      header.append(el('div','report-preview-header__title','Попередній перегляд довідки'),tools);preview.append(header);
      const notice=el('p','report-summary-box','Довідка за останні 24 години та огляд за 7 днів.');
      notice.setAttribute('role','status');preview.append(notice);
      const frame=el('iframe','report-preview-frame');frame.title='Попередній перегляд довідки';frame.style.cssText='width:100%;border:0';frame.hidden=true;
      frame.setAttribute('sandbox','allow-same-origin allow-modals');preview.append(frame);
      tools.hidden=true;
      grid.append(card,preview);main.append(grid);
      const button=(parent,label,fn)=>{const b=el('button','report-toolbar-btn',label);b.onclick=fn;parent.append(b);return b;};
      let active=null, activeKey='', editable=false, ready=false, request=0, previewSize;
      const capture=()=>{if(ready && active) drafts.set(activeKey,{html:frame.contentDocument.documentElement.outerHTML,status:active.status,report:active.report});};
      const editState=()=>{
        edit.disabled=!ready || active?.status==='approved';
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
        ready=true;editState();approve.disabled=!active || active.status==='approved';print.disabled=false;
        doc.addEventListener('input',event=>{
          const field=event.target;
          if(!editable || !field.dataset.reportField)return;
          field.dataset.review=String(!field.textContent.trim()||field.textContent.includes(REVIEW));
          if(active)capture();
        });
      };
      const generate=async()=>{
        if(generateButton.disabled)return;
        generateButton.disabled=true;
        const seq=begin();
        notice.textContent='Читаємо актуальний архів та перевірені оцінки TypeSafe…';
        try {
          const [inputs,dailyDoc,zvitDoc]=await Promise.all([
            loadInputs?loadInputs():{snapshot,analysis},loadTemplate('daily'),loadTemplate('zvit'),
          ]);
          if(current!==session||seq!==request||!title.isConnected)return;
          const now=new Date();
          const summary={};
          for(const [name,doc] of [['daily',dailyDoc],['zvit',zvitDoc]]){
            const selection={period:PERIODS[name],platform:'all',region:'all',dsns:false};
            const r=archiveReport(inputs.snapshot,inputs.analysis,selection,now);
            summary[name]={report:r,doc:fillReport(doc,name,r,inputs.snapshot)};
          }
          generated={inputs,summary};
          showGenerated('daily',seq);
        }catch(e){if(seq===request && current===session){
          active=null; frame.removeAttribute('srcdoc');notice.textContent=e.message;
          tools.hidden=!generated;
        }} finally {generateButton.disabled=false;}
      };
      const showGenerated=(name,seq=begin())=>{
        if(!generated)return;
        const {inputs,summary}=generated;
        const {report,doc}=summary[name];
        const digest=inputs.snapshot.snapshot_sha256 || inputs.analysis?.snapshot_sha256 || null;
        const key=JSON.stringify([digest,inputs.snapshot.live_sha256,name,inputs.analysis?.updated_at,report.generated_at]);
        const saved=drafts.get(key);
        const html=saved?.html||doc.documentElement.outerHTML;
        active={report:saved?.report||report,snapshot:inputs.snapshot,digest,status:saved?.status||'draft'};
        activeKey=key;
        show(new DOMParser().parseFromString(html,'text/html'),seq);
        tools.hidden=false;
        dailyButton.setAttribute('aria-pressed',String(name==='daily'));
        weekButton.setAttribute('aria-pressed',String(name==='zvit'));
        const count=report.statistics;
        notice.textContent=(inputs.warning?inputs.warning+' ':'')+`Оцінки TypeSafe: ${count.assessed} з ${count.posts} публікацій.`;
      };
      const generateButton=button(card,'Згенерувати довідку',generate);
      const dailyButton=button(tools,'Довідка за добу',()=>{if(!generateButton.disabled)showGenerated('daily');});
      const weekButton=button(tools,'Огляд за тиждень',()=>{if(!generateButton.disabled)showGenerated('zvit');});
      const edit=button(tools,'Редагувати',()=>{editable=!editable;editState();capture();});
      const print=button(tools,'Друк',()=>{if(ready)frame.contentWindow.print();});
      const approve=button(tools,'Затвердити та завантажити',()=>{
        if(!active||!ready)return;
        const doc=frame.contentDocument;
        // Approval records review of the complete draft, including visibly
        // unresolved fields; no AI inference is promoted to a verified fact.
        active.status='approved';editable=false;editState();capture();
        const sourceIds=new Set([...Object.values(active.report.evidence).flat(),...(active.report.topics||[]).map(t=>t.post_id),...(active.report.recent||[]),...(active.report.relevant_recent||[]),...Object.values(active.report.candidates||{}).flat(),...Object.values(active.report.roles||{}).flatMap(r=>r.ids)]);
        const artifact={format:'argus-reviewed-report-v1',status:'approved',approved_at:new Date().toISOString(),
          snapshot_sha256:active.digest,report:active.report,html:doc.documentElement.outerHTML,
          sources:active.snapshot.items.filter(p=>sourceIds.has(p.id))
            .map(p=>({id:p.id,url:safeUrl(p.url),published_at:p.published_at,text:p.text})),
          unresolved_fields:[...doc.querySelectorAll('[data-review="true"]')].map(e=>e.dataset.reportField||e.className)};
        const url=URL.createObjectURL(new Blob([JSON.stringify(artifact,null,2)],{type:'application/json'}));
        const a=el('a');a.href=url;a.download='argus-report-reviewed.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
        notice.textContent='Затверджений знімок завантажено. Файл містить джерела, параметри розрахунку та поля для перевірки.';
        approve.disabled=true;
      });
      if(generated)showGenerated('daily');
    }
  };
}
