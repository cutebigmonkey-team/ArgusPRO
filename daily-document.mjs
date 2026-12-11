import {articleFields} from './daily-events.mjs';
import {platformLabel} from './catalog.mjs';
import {dailyView,speakerKey} from './daily-content.mjs';
import {assessment,topicLabels} from './analysis.mjs';
import {extraTopicLabels} from './daily-topics.mjs';
import {toPost,uniqueArchivePosts} from './workspace-data.mjs';
import {partnerDelivery,innovationQuote,publicFeedback,noticeQuote,correspondenceQuote,speakerStatement} from './archive-report.mjs';

const REVIEW='—';
const text=value=>typeof value==='string'?value.trim():'';
export function safeUrl(value){
  try{
    const url=new URL(value);
    return ['https:','http:'].includes(url.protocol)?url.href:'';
  }catch{return '';}
}
const count=n=>n.toLocaleString('uk-UA',{useGrouping:'always'});
const clock=(at,full=false)=>new Date(at).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv',
  ...(full?{year:'numeric',month:'long',day:'numeric'}:{}),hour:'2-digit',minute:'2-digit'});
const endSentence=s=>!s||/[.!?…]$/u.test(s)?s:s+'.';
const rows=(values,manual,n)=>manual?Array(n).fill(null):values.slice(0,n);

function field(el,value,unresolved=false){
  el.textContent=value??REVIEW;
  if(unresolved||value==null)el.dataset.review='true';
  return el;
}
function add(parent,tag,cls,value){
  const el=parent.ownerDocument.createElement(tag);
  if(cls)el.className=cls;
  if(arguments.length===4)field(el,value);
  parent.append(el);
  return el;
}
function cite(parent,post,stamp=false){
  const href=safeUrl(post?.url),at=post?.published_at||post?.publishedAt;
  const name=text(post?.source_name)||text(post?.sourceName)||text(post?.platform)||'Джерело';
  const label=stamp&&Number.isFinite(Date.parse(at))?name+', '+clock(at):name;
  parent.append(' ');
  const source=add(parent,href?'a':'span','source',label);
  if(href){
    source.href=href;source.target='_blank';source.rel='noopener noreferrer';
    if(Number.isFinite(Date.parse(at)))source.title=clock(at,true);
  }else source.dataset.review='true';
}
function quote(post){
  const value=[post?.reportExcerpt,...articleFields(post??{})].map(text).find(v=>/\p{L}/u.test(v));
  if(value)return '«'+value.slice(0,360).trimEnd()+(value.length>360?'…':'')+'»';
}
function headline(post){
  for(const value of [post?.reportExcerpt,post?.title,...articleFields(post??{},false)]){
    for(const part of text(value).split(/[\n]|(?<=[.!?])\s/u)){
      const title=part.trim().replace(/^[\p{Extended_Pictographic}\uFE0F\u200D\p{Emoji_Modifier}!\s]+/u,'');
      if(/\p{L}/u.test(title))return title.length>100?title.slice(0,99).trimEnd()+'…':title;
    }
  }
}
function detail(post,labels){
  for(const line of articleFields(post,false).map(text).join('\n').split(/[\n;]+/)){
    const colon=line.indexOf(':');
    if(colon<0)continue;
    const key=line.slice(0,colon).trim().toLocaleLowerCase('uk');
    const value=line.slice(colon+1).trim();
    if(labels.includes(key)&&value)return value.slice(0,360);
  }
}

function context(group,report,label){
  const partial=report.coverage==='partial';
  const message=partial?'Архів ще завантажується. '+label+' у поточній вибірці немає.':
    label+' за цей період у вибірці немає.';
  add(group,'p','limit',message);
}
function overview(doc,report,partial,manual,items){
  const s=report.statistics,counts=s.origins;
  const start=report.filters?.start,end=report.filters?.end;
  const fmt=(time,options)=>new Date(time*1000).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv',...options});
  const stamp=time=>fmt(time,{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
  const day=manual?null:fmt(end,{day:'numeric',month:'long',year:'numeric'}).replace(/ р[.]$/u,'');
  const period=manual?null:(start==null?'Увесь архів':stamp(start))+' – '+stamp(end)+' за Києвом'+(partial?' · За завантаженими публікаціями':'');
  const logo=new URL('./report-templates/dsns-emblem.svg',import.meta.url).href;
  doc.querySelector('.doc-logo').src=logo;
  doc.querySelector('.doc-art').src=new URL('./report-templates/daily-rescuer.webp',import.meta.url).href;
  field(doc.querySelector('.doc-day'),day);
  field(doc.querySelector('.period'),period);
  const consistent=counts && counts.general+counts.unknown+counts.dsns===s.posts;
  const stats=[['Усього публікацій',s.posts],['«Всі пости»',consistent?counts.general+counts.unknown:null],
    ['«ДСНС ресурси»',consistent?counts.dsns:null]];
  const totals=doc.querySelector('.totals');
  for(const [i,[name,n]] of stats.entries()){
    const box=add(totals,'div','stat');
    const label=add(box,'span','stat-label',name);
    const val=add(box,'strong','card-val',manual?null:n==null?'Не визначено':partial&&!n?'Уточнюється':count(n));
    if(!manual&&(n==null||partial&&!n))val.classList.add('word');
    if(partial && n>0)val.title='За завантаженою частиною архіву';
    label.setAttribute('aria-label',name);
  }
  const mentions=doc.querySelector('.media-mentions .card-val');
  const known=Number.isFinite(s.media_mentions_lower_bound)&&s.media_articles>0;
  field(mentions,manual?null:known ? (partial&&!s.media_mentions_lower_bound?'Уточнюється':(partial?'≥ ':'')+count(s.media_mentions_lower_bound)):
    partial?'Уточнюється':'ЗМІ не визначено',!known);
  if(!manual&&/\p{L}/u.test(mentions.textContent))mentions.classList.add('word');
  const note=[];
  const coverage=s.mention_coverage;
  if(coverage && s.posts){
    if(s.discussion.mentions || known)
      note.push('Прямі згадки ДСНС та посилання на її ресурси у «Всіх постах» — '+count(s.discussion.mentions)+
        (known?', з них у ЗМІ — '+count(s.media_mentions_lower_bound)+'. Перевірено текстів ЗМІ — '+count(coverage.media_texts)+' із '+count(s.media_articles)+'.':'.'));
    if(coverage.unit_only)note.push('Публікацій лише про підрозділи й установи без прямої згадки ДСНС — '+count(coverage.unit_only)+
      ', з них у ЗМІ — '+count(coverage.media_unit_only)+'.');
  }
  if(counts?.unknown)note.push('У стрічці «Всі пости» без позначки походження — '+count(counts.unknown)+'.');
  if(report.daily?.references?.length)note.push('Додаткові відкриті джерела не змінюють показників архіву.');
  const originNote=field(doc.querySelector('.origin-note'),note.join(' '));
  const examples=(coverage?.media_examples||[]).map(id=>items.get(id)).filter(p=>safeUrl(p?.url));
  if(examples.length){
    originNote.append(' Згадки у виданнях ');
    for(const post of examples)cite(originNote,post);
  }
  const ranked=(report.daily_topics||report.topics||[]).filter(t=>Number.isFinite(t.count)&&t.count>0);
  const topics=ranked.slice(0,5);
  const list=doc.querySelector('.topic-list'),summary=doc.querySelector('.daily-topics');
  const topic=t=>topicLabels[t.topic]||extraTopicLabels[t.topic]||'Інше';
  if(manual)field(summary,null);
  else if(topics.length){
    const first=topics[0],second=topics[1];
    const leading=topics.filter(t=>t.count===first.count);
    const title=leading.length===1?'Провідна тема доби — '+topic(first).toLocaleLowerCase('uk'):
      'Теми з найбільшою кількістю публікацій';
    field(doc.querySelector('.lead h2'),title);
    const comparison=leading.length>1?leading.map(t=>topic(t)).join(', ')+' — по '+count(first.count)+'.':
      '«'+topic(first)+'» — '+count(first.count)+(second?', «'+topic(second)+'» — '+count(second.count):'')+'.';
    const tc=s.topic_coverage;
    const detail=tc?' За текстами й доступними оцінками визначено теми для '+count(tc.classified)+' із '+count(s.posts)+
      ' публікацій. Публікацій із кількома темами — '+count(tc.overlap)+'.':'';
    field(summary,comparison+detail);
    for(const item of topics){
      const row=add(list,'li'),name=add(row,'div','topic-name');
      add(name,'span','',topic(item));
      add(name,'strong','',count(item.count));
      const bar=add(row,'span','track');
      bar.setAttribute('aria-hidden','true');
      add(bar,'i','').style.width=(100*item.count/first.count)+'%';
    }
    const more=ranked.slice(5).map(t=>topic(t)+' — '+count(t.count));
    field(doc.querySelector('.topic-note'),(more.length?more.join('. ')+'. ':'')+
      'У кожній темі допис враховано один раз. Теми можуть перетинатися.');
  }else{
    field(summary,s.posts?'За період опрацьовано публікацій — '+count(s.posts)+'. Для виділення провідної теми бракує даних.':
      partial?'Завантажуємо публікації за вибрану добу.':'За вибрану добу в архіві немає публікацій.');
    doc.querySelector('.topics').remove();
    doc.querySelector('.split').classList.add('single');
  }
  if(manual)for(let i=0;i<5;i++)add(list,'li','',null);
  for(const [i,sheet] of [...doc.querySelectorAll('.sheet')].entries()){
    if(i){
      const head=doc.createElement('header');head.className='running';sheet.prepend(head);
      const img=add(head,'img');img.src=logo;img.alt='ДСНС';
      add(head,'b','',doc.querySelector('.doc-org').textContent);
      const info=add(head,'span','','Щоденна аналітична довідка');
      add(info,'time','',day);
    }
    const footer=add(sheet,'footer');
    add(footer,'b','','ARGUS');
    add(footer,'span','edition',partial?'Часткова вибірка':'Щоденна довідка');
    add(footer,'time','',day);
    add(footer,'strong','',String(i+1).padStart(2,'0')+' / 03');
  }
}

export function speakerDetails(person,posts,citations){
  if(!person?.name || !person.role)return;
  for(const post of posts){
    const ref=citations?.get(post.id)?.speaker;
    if(ref && speakerKey(ref[0],ref[1])===speakerKey(person.name,person.role))
      return {post,subject:ref[2],comment:ref[3]};
    const statement=speakerStatement(post,person);
    if(statement)return {post,subject:headline({text:statement.context}),comment:statement.comment};
  }
}

function eventsAndSpeakers(doc,report,items,manual){
  const events=report.daily?.events||(report.topics||[]).map(t=>({id:t.post_id}));
  const group=doc.querySelector('.events');
  if(!manual&&events.length<5)field(doc.querySelector('.top5-label'),'Події у висвітленні ДСНС');
  for(const event of rows(events,manual,5)){
    const p=items.get(event?.id),ref=report.citations?.get(p?.id);
    if(!manual&&!p)continue;
    const line=add(group,'p','post-card');
    const title=event?.title||headline(p);
    const summary=p?.reportExcerpt&&!ref?quote(p):event?.summary||quote(p);
    const lead=event?.location?event.location+'. '+title:title;
    // Avoid repeating a headline when the only text is a one-sentence post.
    const repeated=lead&&summary?.replace(/^«/u,'').startsWith(lead);
    const label=repeated?(event?.location||text(p.source_name)||'Подія дня'):lead;
    add(line,'strong','post-title',endSentence(label));
    line.append(' ');
    add(line,'span','post-text',summary);
    const footer=add(line,'span','post-footer');
    if(p)cite(footer,ref||p,true);
  }
  if(!group.children.length)context(group,report,'Підтверджених подій');
  const people=report.speakers||[],details=doc.querySelector('.speaker-details');
  if(!manual&&!people.length){
    const heading=doc.querySelector('.speaker-heading');
    const statements=(report.daily?.statements||[]).map(id=>items.get(id)).filter(Boolean);
    if(!statements.length){
      context(details,report,'Публікацій із підтвердженим спікером або заявою підрозділу');
      return;
    }
    field(heading,'Офіційні повідомлення підрозділів ДСНС');
    for(const source of statements){
      const line=add(details,'p','institution');
      add(line,'span','statement-text',quote(source));
      cite(line,source,true);
    }
    return;
  }
  for(const person of rows(people,manual,4)){
    const card=add(details,'article','spk-card');
    const personRow=add(card,'div','spk-person');
    if(person?.name)personRow.dataset.initials=person.name.split(/\s+/).slice(0,2).map(t=>t[0]).join('');
    add(personRow,'strong','spk-name',person?.name);
    if(manual||person?.role)add(personRow,'span','spk-pos',person?.role);
    add(personRow,'span','spk-count',manual?null:'Публікацій — '+count(person.count));
    const posts=(person?.ids||[]).map(id=>items.get(id)).filter(Boolean);
    const {post:source,subject,comment}=speakerDetails(person,posts,report.citations)||{};
    const line=add(card,'p','speaker-comment');
    if(manual||subject)add(line,'strong','spk-row-val',endSentence(subject));
    if(manual||comment){
      if(manual||subject)line.append(' ');
      add(line,'span',manual||subject?'spk-thesis':'spk-row-val spk-thesis',comment);
    }
    if(source)cite(line,source,true);
    for(const post of posts)if(post!==source)cite(line,post,true);
  }
  if(report.daily?.references.some(r=>r.speaker)){
    const note=doc.createElement('p');note.className='note';
    note.textContent='Кількість публікацій про кожного спікера враховує матеріали архіву та окремо перевірені джерела без повторів.';
    doc.querySelector('.page-note').replaceWith(note);
  }
}

export function technologyDetails(post,ref){
  if(ref)return ref;
  const literal=innovationQuote(post);
  let task=detail(post,['проблема','завдання']);
  let use=detail(post,['потенціал для дснс','застосування для дснс']);
  if(literal){
    if(/(?:до|для) гасіння|вогонь гасили/iu.test(literal))task||='Гасіння пожежі.';
    else if(/Wärmebildkamera|Brandherde/iu.test(literal))task||='Тепловізійний огляд будівлі після пожежі.';
    else if(/zaginion|thermal (?:camera|drone|imaging)/iu.test(literal))task||='Пошук зниклої людини.';
    else if(/(?:інформує|попереджає|сповіщає) про .{0,50}(?:погодні|метеорологічні) явища/iu.test(literal))
      task||='Попередження про небезпечні погодні явища.';
    else if(/отримувати\s+(?:офіційні\s+)?попередження про/iu.test(literal) && /метеорологічні|погодні/iu.test(literal))
      task||='Оповіщення про небезпечні погодні явища в застосунку «цеПогода».';
    else if(/деблокува|визволил/iu.test(literal))task||='Деблокування людей.';
    else if(/відкачали/iu.test(literal)&&/вод[уи]/iu.test(literal))task||='Відкачування води.';
    else if(/автодрабин/iu.test(literal)&&/врятува|евакуюва/iu.test(literal))task||='Порятунок людей за допомогою автодрабини.';
    else if(/тепловіз/iu.test(literal)&&/(?:обстежили|перевірили) (?:будинок|будівл|приміщення)/iu.test(literal))
      task||='Тепловізійне обстеження будівлі.';
    else if(/тепловіз/iu.test(literal)&&/(?:знайшли|врятували) .{0,24}(?:люд|чоловіка|жінку|дитину|дітей)/iu.test(literal))
      task||='Пошук людей.';
    if(/тепловіз|Wärmebildkamera|thermal (?:camera|drone|imaging)/iu.test(literal))
      use||='Розглянути приклад на заняттях із тепловізійного пошуку та огляду.';
    else if(/пожежн.{0,8}робот|робот.{0,10}гасін/iu.test(literal))
      use||='Відпрацювати на навчаннях взаємодію пожежників з оператором робота.';
    else if(/zaginion/iu.test(literal))use||='Відпрацювати на навчаннях передачу знайденої людини медикам.';
    else if(/погодні|метеорологічні/iu.test(literal))use||='Пояснити жителям, як отримувати офіційні попередження про небезпечну погоду.';
  }
  const source=literal?{reportExcerpt:literal}:post;
  return {title:headline(source),location:detail(post,['країна','розробник']),summary:quote(source),task,use};
}

export function deliveryDetails(post,classified,ref){
  if(ref)return ref;
  const delivery=partnerDelivery(post,classified);
  if(!delivery)return null;
  return {
    donor:delivery.donor||detail(post,['донор','партнер','передав','передала']),
    delivered:delivery.delivered||detail(post,['що передано','передано','допомога']),
    recipient:delivery.recipient||detail(post,['отримувач','одержувач']),
    context:quote({reportExcerpt:delivery.quote})
  };
}

function rescue(doc,report,items,analysis,manual){
  const tech=doc.querySelector('.technologies'),aid=doc.querySelector('.deliveries');
  const reference=id=>report.citations?.get(id);
  const posts=ids=>(ids||[]).map(id=>items.get(id)).filter(Boolean);
  const examples=rows(posts(report.evidence.innovation),manual,4).map(post=>({
    post,entry:post?technologyDetails(post,reference(post.id)?.technology):{}
  }));
  const equipment=(report.daily?.teams||[]).find(row=>items.has(row.id) &&
    !examples.some(entry=>entry.post?.id===row.id));
  const summary=doc.querySelector('.inno-summary');
  if(examples.length){
    const topics=new Set(examples.map(({entry})=>entry.task).filter(Boolean)
      .map(task=>task.replace(/[.]$/u,'').replace(/^[А-ЯІЇЄҐ]/u,c=>c.toLocaleLowerCase('uk'))));
    const focus=[...topics].slice(0,3).join(', ');
    field(summary,manual?null:focus?'Основні завдання — '+focus+'.':
      'Кількість публікацій про рятувальні технології у добірці — '+examples.length+'.');
  }else{
    summary.remove();
    if(!equipment)context(tech,report,'Описів застосування рятувальних технологій');
  }
  for(const {post,entry} of examples){
    const p=add(tech,'p','inno-card');
    // Avoid printing a truncated first line immediately before the same
    // sentence in full. Keep both fields for independent editorial titles.
    const repeated=entry.title?.endsWith('…') && entry.summary?.startsWith('«'+entry.title.slice(0,-1));
    if(entry.location)add(p,'strong','inno-country',endSentence(entry.location)+' ');
    add(p,'strong','inno-title',repeated?entry.summary:endSentence(entry.title));
    if(repeated){
      p.querySelector('.inno-title').classList.add('inno-row-content');
    }else if(manual||entry.summary&&entry.summary!=='«'+entry.title+'»'){
      p.append(' ');
      add(p,'span','inno-row-content',entry.summary);
    }else if(entry.task){
      // When the title is the entire source sentence, use it once.
      p.querySelector('.inno-title').classList.add('inno-row-content');
    }
    if(manual||entry.task){
      p.append(' ');
      add(p,'span','inno-row-content',endSentence(entry.task));
    }
    if(manual||entry.use){
      p.append(' ');
      add(p,'span','inno-dsns',endSentence(entry.use));
    }
    if(post)cite(p,post,true);
  }
  if(!manual && equipment && examples.length<4){
    const p=add(tech,'p','inno-card');
    add(p,'strong','inno-title','Залучення техніки ДСНС.');
    add(p,'span','inno-row-content',' «'+equipment.quote+'»');
    cite(p,items.get(equipment.id),true);
  }
  const deliveredIds=new Set();
  for(const post of rows(posts(report.evidence.partners),manual,3)){
    const delivery=post?deliveryDetails(post,assessment(analysis,post.id)?.topic?.value==='partners',reference(post.id)?.delivery):{};
    if(!delivery)continue;
    const p=add(aid,'p','partner-card');
    if(delivery.donor||manual){
      add(p,'strong','partner-donor-name',delivery.donor);
      p.append('. ');
    }
    if(manual||delivery.delivered){
      add(p,'span','partner-row-val',delivery.delivered);
      p.append('. ');
    }
    if(manual||delivery.recipient){
      p.append('Отримувач — ');
      add(p,'span','partner-row-val',delivery.recipient);
      p.append('. ');
    }
    if(manual||delivery.context&&(!delivery.delivered||!delivery.recipient||delivery.note))
      add(p,'span','partner-description',delivery.context);
    if(delivery.note)add(p,'span','factcheck',' '+delivery.note);
    if(post){deliveredIds.add(post.id);cite(p,post,true);}
  }
  // Partner support for a project is distinct from equipment received.
  if(!manual && deliveredIds.size<3){
    const project=report.daily?.projects?.find(row=>items.has(row.id)&&!deliveredIds.has(row.id));
    if(project){
      const p=add(aid,'p','partner-card partner-project');
      add(p,'strong','partner-donor-name','Підтримка проєкту ДСНС. ');
      add(p,'span','partner-description','«'+project.quote+'»');
      cite(p,items.get(project.id),true);
      if(!deliveredIds.size)add(p,'span','factcheck','Підтвердження передачі майна за звітну добу у вибірці немає.');
    }
  }
  if(!aid.children.length)context(aid,report,'Підтверджених повідомлень про передану допомогу');
}

function platformTable(doc,report,items,manual,partial){
  const metrics=report.platform_metrics||{};
  const body=doc.querySelector('.sm-platforms tbody'),table=body.parentElement;
  // A missing platform is an absence of observations, never a measured zero.
  const byPlatform=new Map((report.platforms||[]).map(p=>[p.platform,p]));
  for(const [key,row] of Object.entries(metrics))byPlatform.set(key,row);
  const platforms=manual?['telegram','facebook','instagram','x','threads']:
    [...byPlatform.keys()].filter(key=>byPlatform.get(key).posts>0)
      .sort((a,b)=>byPlatform.get(b).posts-byPlatform.get(a).posts||String(a).localeCompare(String(b),'uk'));
  const info=doc.querySelector('.sm-info');
  const intro=doc.querySelector('.platform-intro');
  const most=byPlatform.get(platforms[0])?.posts;
  let total=0,hasFloor=partial,latestAt=0;
  const columns=[['Взаємодії','sm-interactions'],['Коментарі','sm-comments'],['Перегляди','sm-views']];
  const totals=columns.map(()=>({total:0,known:0,lower_bound:partial}));
  function metricCell(tr,i,stat,floor){
    const [label,cls]=columns[i];
    const td=add(tr,'td','sm-metrics '+cls);
    td.dataset.label=label;
    if(manual)field(td,null);
    else if(!stat?.known || (floor&&!stat.total)){
      td.classList.add('sm-missing');
      field(td,'н/д');
      td.title='Недостатньо підтверджених даних';
    }else{
      if(floor)hasFloor=true;
      field(td,(floor?'≥ ':'')+count(stat.total));
    }
    return td;
  }

  for(const key of platforms){
    const row=byPlatform.get(key)||{};
    const tr=add(body,'tr','sm-platform-card');
    const platform=add(tr,'td','sm-platform-head',platformLabel(key)||'Інші джерела');
    if(!manual){
      const bar=add(platform,'span','meter');bar.setAttribute('aria-hidden','true');
      add(bar,'i','').style.width=(100*row.posts/most)+'%';
    }
    add(tr,'td','sm-total',manual?null:(partial?'≥ ':'')+count(row.posts));
    if(!manual)total+=row.posts;
    const latest=items.get(row.last_post_id),at=latest?.published_at||latest?.publishedAt;
    const recent=add(tr,'td','sm-recent');
    if(latest&&Number.isFinite(Date.parse(at))){
      latestAt=Math.max(latestAt,Date.parse(at));
      const stamp=new Date(at).toLocaleString('uk-UA',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',timeZone:'Europe/Kyiv'});
      const href=safeUrl(latest.url);
      const link=add(recent,href?'a':'span','latest-post',stamp);
      if(href){link.href=href;link.target='_blank';link.rel='noopener noreferrer';}
      link.title=[text(latest.source_name),clock(at,true)].filter(Boolean).join(' · ');
    }else field(recent,manual?null:'Час уточнюється',true);
    const {likes,comments:replies,views,shares}=row;
    const lower=stat=>partial||stat?.lower_bound||stat?.known<row.posts;
    const engagement=(likes?.known||replies?.known)?{
      total:(likes?.total||0)+(replies?.total||0),known:row.posts,
      lower_bound:!likes?.known||!replies?.known||lower(likes)||lower(replies)
    }:null;
    const [interactions,commentsCell,viewsCell]=[engagement,replies,views].map((stat,i)=>{
      const floor=!stat?.known || lower(stat);
      const aggregate=totals[i];
      if(stat?.known){
        aggregate.known+=stat.known;
        aggregate.total+=stat.total;
      }
      if(floor)aggregate.lower_bound=true;
      return metricCell(tr,i,stat,floor);
    });
    const detail=[[likes,'Реакції'],[shares,'Поширення']].filter(([stat])=>stat?.known&&(!lower(stat)||stat.total))
      .map(([stat,label])=>label+' — '+(lower(stat)?'≥ ':'')+count(stat.total));
    if(detail.length)interactions.title=detail.join('. ');
    if(!manual)for(const [cell,stat] of [[commentsCell,replies],[viewsCell,views]])
      cell.title='Дані є для '+count(stat?.known||0)+' із '+count(row.posts)+' дописів.';
  }
  if(manual)field(intro,null);
  else if(total){
    const leaders=platforms.filter(k=>byPlatform.get(k).posts===most);
    const lead=leaders.length===1?platformLabel(leaders[0])+' — '+share(most,total)+' публікацій.':
      'Платформ із публікаціями — '+count(platforms.length)+'.';
    const replies=totals[1];
    const gap=latestAt?Math.floor((report.filters?.end*1000-latestAt)/60000):0;
    const lag=gap>=30?' Остання публікація у вибірці — '+clock(latestAt)+
      ', за '+count(gap)+' хв до кінця періоду.':'';
    field(intro,lead+(replies.known&&(replies.total||!replies.lower_bound)?
      ' Коментарі за доступними даними — '+(replies.lower_bound?'щонайменше ':'')+count(replies.total)+'.':'')+lag);
  }else intro.remove();
  if(manual)field(info,null);
  else if(platforms.length){
    const tr=add(table.createTFoot(),'tr');
    add(tr,'th','','Разом').scope='row';
    add(tr,'td','sm-grand-total',(partial?'≥ ':'')+count(total));
    add(tr,'td','sm-period',partial?'Часткова вибірка':'За період');
    totals.forEach((stat,i)=>metricCell(tr,i,stat,stat.lower_bound));
    const legend=hasFloor?' Знак ≥ позначає мінімальне підтверджене значення.':'';
    const known=totals[1].known||totals[2].known
      ?' Дані про коментарі є для '+count(totals[1].known)+' із '+count(total)+' дописів, про перегляди — для '+count(totals[2].known)+'.':'';
    const leading=byPlatform.get(platforms[0]),withComments=leading.comments?.known||0;
    const bySource=withComments>0&&withComments<leading.posts&&platforms.length>1?
      ' '+platformLabel(platforms[0])+' — дані про коментарі для '+count(withComments)+' із '+count(leading.posts)+' дописів.':'';
    field(info,'Час за Києвом. Взаємодії — реакції та коментарі під дописами звітної доби. «н/д» означає, що даних недостатньо.'+legend+known+bySource);
  }else{
    table.remove();
    field(info,partial?'Триває завантаження публікацій за звітний період.':'У межах звітного періоду архів не містить публікацій.',true);
  }
  const reach=doc.querySelector('.reach');
  const found=report.statistics.undated_discoveries;
  if(found?.posts){
    const details=doc.createElement('p');
    details.className='limit undated-discoveries';
    const breakdown=(counts,label)=>Object.entries(counts)
      .sort(([a,n],[b,m])=>m-n || a.localeCompare(b,'uk'))
      .map(([key,n])=>label(key)+' — '+count(n)).join(', ');
    add(details,'strong','','Дописи без дати публікації. ');
    details.append('За добу виявлено '+(partial?'щонайменше ':'')+count(found.posts)+
      ' ('+breakdown(found.platforms,key=>platformLabel(key)||'Інші джерела')+'). До підсумків за датою публікації їх не включено.');
    if(found.mentions)details.append(' Зовнішніх згадок ДСНС — '+count(found.mentions)+
      (found.media_mentions?', з них у ЗМІ — '+count(found.media_mentions):'')+'.');
    const subjects=breakdown(found.topics,key=>topicLabels[key]||extraTopicLabels[key]||'Інше');
    if(subjects)details.append(' '+subjects+'.'+(Object.keys(found.topics).length>1?' Теми можуть перетинатися.':''));
    reach.after(details);
  }
  const known=Number.isFinite(report.statistics.reach_lower_bound);
  if(!known&&!manual){
    field(reach,'Унікальне охоплення аудиторії невідоме. Перегляди не визначають кількість людей.');
    return;
  }
  reach.append('Підтверджене охоплення — ');
  field(add(reach,'span','card-val'),manual?null:'≥ '+count(report.statistics.reach_lower_bound));
  reach.append('. Нижня межа відповідає найбільшому відомому охопленню одного допису.');
}

const toneLabels=[
  ['positive','Позитивні','позитивних','позитивне'],
  ['neutral','Нейтральні','нейтральних','нейтральне'],
  ['negative','Негативні','негативних','негативне'],
];
const share=(n,total)=>{
  const pct=100*n/total;
  if(n>0&&pct<0.05)return '<0,1 %';
  if(n<total&&pct>=99.95)return '>99,9 %';
  return pct.toLocaleString('uk-UA',{minimumFractionDigits:1,maximumFractionDigits:1})+' %';
};
function tonePlot(container,kind,title,caption,rows,total){
  if(!total)return;
  // Serialize bars with the approved document. They must not depend on a
  // running script, canvas bitmap, external chart service or editable labels.
  const fig=add(container,'figure','tone-plot tone-'+kind);
  const heading=add(fig,'figcaption','');
  add(heading,'strong','',title);
  add(heading,'span','tone-caption',caption);
  if(kind==='general'){
    const ring=add(fig,'div','tone-ring');
    ring.setAttribute('aria-hidden','true');
    const green=rows[0][2]*100/total,blue=(rows[0][2]+rows[1][2])*100/total;
    ring.style.background='conic-gradient(#148373 0 '+green+'%,#155aa8 '+green+'% '+blue+'%,#cc584b '+blue+'% 100%)';
    add(ring,'span','',count(total));
  }
  for(const [key,label,n] of rows){
    const row=add(fig,'div','tone-row tone-'+key);
    add(row,'span','tone-label',label);
    const track=add(row,'span','tone-track');
    track.setAttribute('aria-hidden','true');
    add(track,'span','tone-bar').style.width=(100*n/total)+'%';
    add(row,'span','tone-count',count(n));
    add(row,'span','tone-share',share(n,total));
  }
}
function describeTone(data,total){
  const [first,second,third]=[...toneLabels].sort((a,b)=>data[b[0]]-data[a[0]]);
  const a=data[first[0]],b=data[second[0]];
  if(total===1)return 'Єдиний оцінений текст має '+first[3].slice(0,-1)+'ий тон.';
  if(a===data[third[0]])return 'Позитивних, нейтральних і негативних текстів порівну.';
  const pair=first[2][0].toLocaleUpperCase('uk')+first[2].slice(1)+' і '+second[2]+' текстів';
  if(a===b)return pair+' порівну — по '+count(a)+'.';
  if(b&&a-b<=total*0.02)return pair+' майже порівну ('+count(a)+' і '+count(b)+').';
  if(a===total)return 'Усі оцінені тексти мають '+first[3].slice(0,-1)+'ий тон.';
  return 'Серед оцінених текстів найбільше '+first[2]+' — '+count(a)+' ('+share(a,total)+').';
}

function tone(doc,s,manual){
  const plots=doc.querySelector('.tone-plots');
  const general=s.post_tone;
  const known=general?general.positive+general.neutral+general.negative:0;
  const classified=s.sentiment_classified||0;
  const checked=s.assessed??classified;
  const distribution=data=>toneLabels.map(([key,label])=>[key,label,data[key]]);
  const rest=Number.isSafeInteger(general?.unclassified)&&general.unclassified>0
    ?' Без тексту — '+count(general.unclassified)+'.':'';
  if(known){
    tonePlot(plots,'general','Загальний тон текстів',
      'Оцінено '+count(known)+' із '+count(s.posts)+' ('+share(known,s.posts)+')',distribution(general),known);
    const estimated=Number.isSafeInteger(general.estimated)&&general.estimated>0&&general.estimated<=known
      ?' Попередніх оцінок — '+count(general.estimated)+'. Вони мають нижчий рівень упевненості й входять до підсумку.':'';
    const extra=general.supplemental;
    const detail=Number.isInteger(extra)&&extra>0&&extra<=known
      ?' За заголовком або фрагментами тексту оцінено '+count(extra)+' із '+count(known)+' матеріалів із визначеним тоном.':'';
    field(doc.querySelector('.tone-note'),describeTone(general,known)+detail+estimated+rest);
  }else if(manual)field(doc.querySelector('.tone-note'),null);
  else if(rest)field(doc.querySelector('.tone-note'),'Немає оцінок загального тону.'+rest);
  else doc.querySelector('.tone-note').remove();

  // A completed TypeSafe check may contain no applicable sentiment. In this
  // case show verified coverage, never a fabricated neutral classification.
  if(classified){
    tonePlot(plots,'service','Ставлення до ДСНС',
      'TypeSafe · оцінено '+count(classified)+' із '+count(checked)+' перевірених',distribution(s),classified);
  }else if(checked&&s.posts){
    tonePlot(plots,'checks','Перевірка щодо ДСНС','TypeSafe · у вибірці '+count(s.posts),
      [['checked','Перевірено',checked],['remaining','Без перевірки',s.posts-checked]],s.posts);
  }
  if(!plots.children.length)plots.remove();
  const service=[];
  if(checked){
    if(classified===1){
      const entry=toneLabels.find(([key])=>s[key]===1);
      service.push('В одному матеріалі ставлення до ДСНС '+entry[3]+'. Цієї оцінки недостатньо для висновку про всю вибірку.');
    }else if(classified){
      service.push('Кількість публікацій із визначеним ставленням до ДСНС — '+count(classified)+' із '+count(s.posts)+'.');
    }
    if(s.sentiment_not_applicable===checked){
      service.push('За показником «Ставлення до ДСНС» усі перевірені матеріали отримали позначку «Не застосовується».');
    }else if(s.sentiment_not_applicable){
      service.push('Матеріали, до яких оцінка не застосовується, — '+count(s.sentiment_not_applicable)+'.');
    }
    if(s.sentiment_unknown)service.push('Невизначене ставлення — '+count(s.sentiment_unknown)+'.');
    if(classified&&checked<s.posts)service.push('Без перевірки TypeSafe — '+count(s.posts-checked)+'.');
    if(!classified&&general?.negative)service.push('Негативний тон публікації сам по собі не свідчить про критику служби.');
  }else if(s.posts){
    service.push('За цей період немає підтверджених оцінок TypeSafe щодо ДСНС. Кількість публікацій — '+count(s.posts)+'.');
  }else service.push('За звітний період немає публікацій для аналізу тональності.');
  field(doc.querySelector('.tone-coverage'),manual?null:service.join(' '),!checked);
  const totals=doc.querySelector('.pn-empty');
  if(!manual&&classified<2)totals.classList.add('pending');
  for(const [key,label] of [['positive_neutral_percent','Позитивні й нейтральні оцінки разом'],['negative_percent','Негативні']]){
    const known=Number.isFinite(s[key]);
    totals.append(label+' — ');
    field(add(totals,'span','card-val'),manual?null:known?s[key].toLocaleString('uk-UA')+'%':'Без оцінки',!known);
    totals.append('. ');
  }
  const flags=[];
  for(const [key,metric,label,none] of [
    ['resonance','resonance','Резонансні дописи','Резонансних дописів'],
    ['complaint','complaints','Скарги','Скарг'],
    ['critical','critical','Критичні повідомлення','Критичних повідомлень']
  ]){
    const n=s.flag_coverage?.[key]??s.assessed;
    if(!n||!Number.isFinite(s[metric]))continue;
    flags.push(s[metric]?label+' — '+count(s[metric])+' із '+count(n)+' ('+share(s[metric],n)+').':
      none+' не виявлено (перевірено '+count(n)+').');
  }
  const d=s.discussion;
  if(d?.mentions){
    const activity=[];
    if(d.reactions)activity.push('реакцій — щонайменше '+count(d.reactions));
    if(d.comments)activity.push('коментарів — щонайменше '+count(d.comments));
    flags.push('Кількість дописів із прямою згадкою ДСНС у розділі «Всі пости» — '+count(d.mentions)+'.'+
      (activity.length?' За доступними лічильниками '+activity.join(', ')+'.':''));
  }
  if(!flags.length)flags.push(s.posts?'Підтверджених оцінок скарг і резонансу за період немає.':'За цей період немає публікацій.');
  field(doc.querySelector('.pn-priority'),manual?null:flags.join(' '));
}

function feedback(doc,report,items,analysis,manual){
  // Urgency alone says nothing about an author's attitude to the service.
  const e=report.evidence,crises=new Set([...(e.publicComplaints||[]),...(e.complaints||[]),...(e.reputationRisks||[])]);
  const seen=new Map();
  const columns=doc.querySelectorAll('.pn-col');
  for(const [i,col] of [...columns].entries()){
    const rated=(i?e.negative:e.positive)||[];
    const examples=(i?e.publicComplaints:e.publicThanks)||[];
    const ids=[...new Set([...rated,...examples,...(i?e.editorialRisks||[]:[])])];
    for(const id of rows(ids,manual,2)){
      const post=items.get(id);
      if(!manual&&(!post||seen.has(id)))continue;
      const ref=report.citations?.get(id),note=i?ref?.risk:ref?.thanks;
      const title=note?.[0]||(rated.includes(id)?(i?'Негативна згадка':'Позитивна згадка'):
        (i?'Публічна скарга, позиція автора':'Публічна подяка'));
      const literal=post&&examples.includes(id)&&publicFeedback(post);
      const body=note?.[1]||quote(literal?{reportExcerpt:literal.quote}:post);
      const p=add(col,'p','pn-card');
      seen.set(id,p);
      add(p,'strong','pn-card-title',manual?null:endSentence(title));
      p.append(' ');
      add(p,'span','pn-card-text'+(crises.has(id)?' crisis-quote':''),body);
      if(post)cite(p,post);
    }
  }
  const group=doc.querySelector('.risks');
  // Cite a measured discussion when no direct feedback or risk has
  // been established. It is not itself a finding of criticism or praise.
  const example=items.get(e.discussion);
  if(!manual && !seen.size && !crises.size && example && safeUrl(example.url)){
    const entry=toPost(example),activity=[];
    const observed=report.observed_comments?.[example.id];
    if(entry.likesKnown)activity.push('реакцій — '+count(entry.likes));
    if(observed)activity.push('коментарів — щонайменше '+count(observed));
    else if(entry.commentsKnown)activity.push('коментарів — '+count(entry.commentsCount));
    if(activity.length){
      const p=add(group,'p','discussion-card');
      add(p,'strong','','Приклад згадки з відгуком аудиторії. ');
      const title=headline(example);
      if(title)add(p,'span','',endSentence(title)+' ');
      add(p,'span','note',activity.join(', ').replace(/^./u,ch=>ch.toLocaleUpperCase('uk'))+'.');
      cite(p,example,true);
    }
  }
  for(const id of [...crises].slice(0,3)){
    const post=items.get(id);
    if(!post)continue;
    const a=assessment(analysis,id);
    const levels={high:'високий',medium:'середній',low:'низький'};
    const info=[],metrics=toPost(post),observed=report.observed_comments?.[id];
    if(Object.hasOwn(levels,a?.risk?.value))info.push('Рівень ризику — '+levels[a.risk.value]);
    if(metrics.likesKnown)info.push('Реакції — '+metrics.likes);
    if(observed)info.push('Коментарі — ≥ '+observed);
    else if(metrics.commentsKnown)info.push('Коментарі — '+metrics.commentsCount);
    if(seen.has(id)){
      if(info.length)add(seen.get(id),'span','note',' '+info.join('. ')+'.');
      continue;
    }
    const p=add(group,'p','crisis-card');
    const complaint=e.publicComplaints?.includes(id)||a?.complaint?.value===true;
    add(p,'strong','',complaint?'Скарга, позиція автора. ':'Негативна згадка про ДСНС. ');
    add(p,'span','crisis-quote',quote(post));
    if(info.length)add(p,'span','note',' '+info.join('. ')+'.');
    cite(p,post);
  }
}

function foreignMedia(doc,report,items,manual){
  const group=doc.querySelector('.foreign'),e=report.evidence,seen=new Set();
  const civil=add(group,'ul','civil-list');
  let foreign=false;
  for(const [key,cls,limit,label] of [
    ...(!manual?[['critical','urgent-notice',2,'Критичне повідомлення за оцінкою TypeSafe']]:[]),
    ['civilEmergencies','civil-notice',3,'Повідомлення російського джерела'],
    ['civilResponse','enemy-card',2,'Заява МНС РФ'],
    ['officialCorrections','prop-text',2,'Офіційне спростування'],
    ['informationNotices','notice',2,'Протидія дезінформації'],
    ['civilNotices','notice',2,'Евакуація цивільних'],
    ['correspondence','notice',1,'Звернення та запити']
  ]){
    for(const id of rows(e[key]||[],manual,manual?1:limit)){
      const post=items.get(id);
      if(!manual&&(!post||seen.has(id)))continue;
      const literal=post&&(key==='correspondence'?correspondenceQuote(post):key.endsWith('Notices')?noticeQuote(post,key):null);
      const body=(key==='civilEmergencies' && report.citations?.get(id)?.civil)||quote(literal?{reportExcerpt:literal}:post);
      if(!manual&&!body)continue;
      if(key==='civilEmergencies'||key==='civilResponse'||key==='critical' &&
          (e.civilEmergencies?.includes(id)||e.civilResponse?.includes(id)))foreign=true;
      seen.add(id);
      const line=add(civil,'li',cls);
      add(line,'strong','',label+'. ');
      add(line,'span','',body);
      if(post)cite(line,post,true);
    }
  }
  if(!manual&&foreign){
    const caveat=doc.createElement('p');
    caveat.textContent='Повідомлення російських джерел потребують незалежної перевірки.';
    civil.before(caveat);
  }
  if(!civil.children.length)context(group,report,'Повідомлень про евакуацію, інформаційні загрози чи спростування з підтвердженим джерелом');
  const recommendation=doc.querySelector('.recommendation p');
  const flags=[...(e.publicComplaints||[]),...(e.complaints||[]),...(e.critical||[]),...(e.reputationRisks||[])];
  const advice=flags.length?'Перевірити першоджерела повідомлень, що потребують реагування, і звірити їх із позицією відповідних підрозділів.':
    e.officialCorrections?.length||e.informationNotices?.length?'Додати до роз’яснень посилання на першоджерела. Перевірити, чи опублікували медіа уточнення.':
    foreign?'Звірити повідомлення російських каналів з незалежними джерелами перед цитуванням.':
    report.statistics.posts?'В оновленнях про події зазначати час, джерело даних і поточний стан рятувальних робіт.':
    'Перевірити звітний період і завантаження архіву перед підготовкою висновків.';
  field(recommendation,manual?null:advice);
}

// The editor and print view use one document. The template contains no
// sample stories or fixed figures. Every excerpt is inserted as plain text.
function render(doc,template,report,snapshot,analysis){
  if(template!=='daily')throw new Error('Невідомий шаблон довідки');
  const manual=!report;
  const items=new Map(uniqueArchivePosts(snapshot.items).map(post=>{
    const score=analysis?.assessments?.[post.id];
    return [post.id,assessment(analysis,post.id)&&text(score?.excerpt)?{...post,reportExcerpt:score.excerpt}:post];
  }));
  report=manual?{statistics:{},evidence:{}}:dailyView(report,items);
  const partial=!!(snapshot.partial||snapshot.live_degraded||report.coverage==='partial');

  overview(doc,report,partial,manual,items);
  eventsAndSpeakers(doc,report,items,manual);
  rescue(doc,report,items,analysis,manual);
  platformTable(doc,report,items,manual,partial);
  tone(doc,report.statistics,manual);
  feedback(doc,report,items,analysis,manual);
  foreignMedia(doc,report,items,manual);

  return doc;
}
export function cleanTemplate(doc,template){return render(doc,template,null,{items:[]});}
export function fillReport(doc,template,report,snapshot,analysis){return render(doc,template,report,snapshot,analysis);}
