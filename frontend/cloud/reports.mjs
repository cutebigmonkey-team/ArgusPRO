import {topicLabels} from './analysis.mjs';
const REVIEW = '—*';
const text = value => typeof value === 'string' ? value : '';
const safeUrl = value => {try {const u=new URL(value);return ['https:','http:'].includes(u.protocol)?u.href:'';}catch{return '';}};
const date = value => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'}) : REVIEW;
const number = value => Number.isFinite(value) ? String(value) : REVIEW;
const staticDaily = '.doc-title,.doc-org,.sec-title,.card-lbl,.top5-label,.post-num,thead th,.rank,.spk-row-lbl,.pn-head,.pn-head-icon,.inno-row-icon,.inno-row-lbl,.partner-row-lbl,.enemy-sec-title,.enemy-row-icon,.enemy-row-lbl,.prop-num,.sm-platform-head,.sm-stat-lbl';
const staticZvit = '.ph-dept,.ph-sub,.ph-title,.ph-num,.sec,.m-lbl,.nt-hd,thead th,.lbl,.ev-n,.risk-hd,.box-hd';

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
  const value=text(post?.text).trim();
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
    // Media-only mention counts and reach are not present in the archive.
    // Leave these exact fields for verification instead of relabeling them.
    set(doc,'.card-val',percent(s.positive_neutral_percent),1);
    set(doc,'.card-val',percent(s.negative_percent),2);
    [...doc.querySelectorAll('.post-card')].forEach((card,i)=>{
      const topic=report.topics?.[i], p=items.get(topic?.post_id);if(!p)return;
      set(card,'.post-title',topicLabels[topic.topic] || REVIEW);
      set(card,'.post-text',excerpt(p));set(card,'.post-source',text(p.source_name)||p.platform);
      set(card,'.post-date',date(p.published_at));set(card,'.post-mentions',topic.count+' публікацій');
      set(card,'.post-footer span:last-child',safeUrl(p.url)?new URL(p.url).hostname:REVIEW);
      const source=card.querySelector('.post-footer span:last-child');if(source)source.title=safeUrl(p.url);
    });
    const columns=doc.querySelectorAll('.pn-col');
    for(const [i,key] of [[0,'positive'],[1,'negative']]) if(columns[i]) fillCards(columns[i],'.pn-card',report.evidence[key],items,{'.pn-card-title':'excerpt','.pn-card-text':'excerpt','.pn-date':'date'});
    fillCards(doc,'.inno-card',report.evidence.innovation,items,{'.inno-title':'excerpt'});
    fillCards(doc,'.partner-card',report.evidence.partners,items,{'.partner-org':'source'});
    const crisis=[...new Set([...report.evidence.critical,...report.evidence.complaints])];
    fillCards(doc,'.crisis-card',crisis,items,{'.crisis-quote':'excerpt'});
    set(doc,'.pn-priority',`Оцінено ${s.assessed} з ${s.posts} публікацій. Критичні: ${s.critical}; скарги: ${s.complaints}; сигнали резонансу: ${s.resonance}. Потребує перевірки.`);
    for(const [i,key,label] of [[0,'positive','Позитивний'],[1,'neutral','Нейтральний'],[2,'negative','Негативний']])
      set(doc,'.sent-lbl',`${label} — ${s.sentiment_classified ? s[key]+' / '+s.sentiment_classified : REVIEW}`,i);
  } else {
    set(doc,'.ph-date',period+' | * — перевірити');
    set(doc,'.m-val',number(s.posts),1);set(doc,'.m-val',number(s.engagement),2);
    set(doc,'.m-val',percent(s.negative_percent),3);
    set(doc,'.m-val',s.sentiment_classified ? number(s.negative) : REVIEW,4);
    // Distinct incidents, disinformation and named-person activity have no
    // verified structured evidence. Their existing slots remain marked.
    const risks=[...new Set([...report.evidence.critical,...report.evidence.complaints])];
    [...doc.querySelectorAll('.ri')].forEach((el,i)=>{const p=items.get(risks[i]);if(p)direct(el,excerpt(p)+' '+safeUrl(p.url));});
  }
  return doc;
}

export function createReportsController() {
  let snapshot=null, analysis=null, session=0;
  const drafts=new Map();
  return {
    update(s,a) {snapshot=s;analysis=a;},
    clear() {snapshot=null;analysis=null;drafts.clear();session++;},
    mount(main) {
      const current=session;
      const el=(tag,cls,value)=>{const e=document.createElement(tag);e.className=cls||'';if(value!=null)e.textContent=value;return e;};
      const title=el('h1','page-header__title','Аналітична довідка');main.append(title);
      if(!analysis) {main.append(el('p','empty-state','Актуальні результати backend ще не підготовлено. Довідка не заповнюється демонстраційними даними.'));return;}
      const grid=el('div','reports-new-grid'), panel=el('div','report-param-panel'), card=el('div','section-card');
      const preview=el('div','section-card'), header=el('div','report-preview-header'), tools=el('div','report-preview-header__toolbar');
      header.append(el('div','report-preview-header__title','Попередній перегляд довідки'),tools);preview.append(header);
      const notice=el('p','report-summary-box');preview.append(notice);
      const frame=el('iframe','report-preview-frame');frame.title='Попередній перегляд довідки';frame.style.cssText='width:100%;min-height:1150px;border:0';
      frame.setAttribute('sandbox','allow-same-origin allow-modals');preview.append(frame);
      card.style.padding='20px';card.append(el('div','report-param-panel__title','Параметри довідки'));
      panel.append(card);grid.append(preview,panel);main.append(grid);
      const choose=(label,values)=>{const wrap=el('label','form-field'),select=el('select','form-input');wrap.style.cssText='display:flex;flex-direction:column;gap:6px;margin:14px 0';select.style.cssText='width:100%;padding:8px';wrap.append(el('span','form-field__label',label),select);for(const [id,name] of values){const o=el('option','',name);o.value=id;select.append(o);}card.append(wrap);return select;};
      const template=choose('Шаблон',[['daily','Щоденна аналітична довідка'],['zvit','Моніторинг відкритих джерел']]);
      const period=choose('Період',[['7d','7 днів'],['today','Сьогодні'],['24h','24 години'],['48h','48 годин'],['30d','30 днів'],['all','Весь період'],...analysis.reports.filter(r=>r.filters.period==='custom').map((r,i)=>['custom:'+i,r.filters.customFrom+' — '+r.filters.customTo])]);
      const region=choose('Регіон',[['all','Усі регіони'],...[...new Set(analysis.reports.map(r=>r.filters.region).filter(v=>v!=='all'))].map(v=>[v,v])]);
      const platform=choose('Платформа джерел',[['all','Усі платформи'],...[...new Set(analysis.reports.map(r=>r.filters.platform).filter(v=>v!=='all'))].map(v=>[v,v])]);
      const origin=choose('Джерела',[['all','Усі'],['dsns','Тільки офіційні ресурси ДСНС']]);
      const button=(parent,label,fn)=>{const b=el('button','report-toolbar-btn',label);b.onclick=fn;parent.append(b);return b;};
      let active=null, activeKey='', editable=true, loading=false, request=0;
      const capture=()=>{if(activeKey && frame.contentDocument?.body && active) drafts.set(activeKey,{html:frame.contentDocument.documentElement.outerHTML,status:active.status});};
      const editState=()=>{for(const field of frame.contentDocument?.querySelectorAll('[data-report-field]')||[])field.contentEditable=editable&&active?.status!=='approved'?'plaintext-only':'false';};
      frame.onload=()=>{editState();frame.contentDocument?.addEventListener('input',event=>{
        if(event.target.dataset.reportField){event.target.dataset.review=String(!event.target.textContent.trim()||event.target.textContent.includes(REVIEW));capture();}
      });};
      const generate=async()=>{
        const seq=++request;capture();loading=true;approve.disabled=true;
        try {
          let r;
          if(period.value.startsWith('custom:'))r=analysis.reports.filter(r=>r.filters.period==='custom')[Number(period.value.split(':')[1])];
          else r=analysis.reports.find(r=>r.filters.period===period.value&&r.filters.platform===platform.value&&r.filters.region===region.value&&r.filters.dsns===(origin.value==='dsns'));
          if(!r)throw new Error('Для цього набору фільтрів backend ще не підготував довідку.');
          const key=analysis.snapshot_sha256+':'+template.value+':'+JSON.stringify(r.filters);
          const saved=drafts.get(key);
          let html=saved?.html;
          if(!html){const response=await fetch('./report-templates/'+template.value+'.html',{credentials:'omit'});if(!response.ok)throw new Error('Шаблон недоступний.');
            const doc=new DOMParser().parseFromString(await response.text(),'text/html');
            html=fillReport(doc,template.value,r,snapshot).documentElement.outerHTML;}
          if(current!==session||seq!==request||!main.isConnected)return;
          active={report:r,status:saved?.status||'draft'};activeKey=key;frame.srcdoc=html;
          notice.textContent=`${r.statistics.posts} публікацій; оцінено ${r.statistics.assessed}. Частки тональності — лише серед ${r.statistics.sentiment_classified} класифікованих. Розрахунок: ${date(r.generated_at)}. ${r.note} Чернетка зберігається лише в поточному сеансі. «—*» — поле для перевірки.`;
          approve.disabled=active.status==='approved';
        }catch(e){active=null;frame.removeAttribute('srcdoc');notice.textContent=e.message;}
        finally{loading=false;}
      };
      button(card,'Згенерувати довідку',generate);
      button(tools,'Редагування / Перегляд',()=>{editable=!editable;editState();capture();});
      button(tools,'Друк',()=>{if(active&&!loading)frame.contentWindow.print();});
      const approve=button(tools,'Затвердити та завантажити',()=>{
        if(!active||loading)return;
        const doc=frame.contentDocument;
        // Approval records review of the complete draft, including visibly
        // unresolved fields; no AI inference is promoted to a verified fact.
        active.status='approved';editable=false;editState();capture();
        const artifact={format:'argus-reviewed-report-v1',status:'approved',approved_at:new Date().toISOString(),
          snapshot_sha256:analysis.snapshot_sha256,report:active.report,html:doc.documentElement.outerHTML,
          sources:snapshot.items.filter(p=>new Set([...Object.values(active.report.evidence).flat(),...(active.report.topics||[]).map(t=>t.post_id)]).has(p.id))
            .map(p=>({id:p.id,url:safeUrl(p.url),published_at:p.published_at,text:p.text})),
          unresolved_fields:[...doc.querySelectorAll('[data-review="true"]')].map(e=>e.dataset.reportField||e.className)};
        const url=URL.createObjectURL(new Blob([JSON.stringify(artifact,null,2)],{type:'application/json'}));
        const a=el('a');a.href=url;a.download='argus-report-reviewed.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
        notice.textContent='Затверджений знімок завантажено. Поля для перевірки залишено видимими; файл містить джерела й параметри SQL-розрахунку. До хмарного архіву довідку не записано.';
        approve.disabled=true;
      });
      for(const select of [template,period,region,platform,origin])select.onchange=()=>{capture();active=null;approve.disabled=true;notice.textContent='Натисніть «Згенерувати довідку», щоб застосувати параметри.';};
      generate();
    }
  };
}
