import {dailyView} from './daily-content.mjs';
import {assessment,topicLabels} from './analysis.mjs';
import {toPost,uniqueArchivePosts} from './workspace-data.mjs';
import {partnerDelivery,innovationQuote,publicFeedback} from './archive-report.mjs';

const REVIEW='—';
const text=value=>typeof value==='string'?value.trim():'';
export function safeUrl(value){
  try{
    const url=new URL(value);
    return ['https:','http:'].includes(url.protocol)?url.href:'';
  }catch{return '';}
}
const count=n=>n.toLocaleString('uk-UA');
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
  const name=text(post?.source_name)||text(post?.platform)||'Джерело';
  const label=stamp&&Number.isFinite(Date.parse(at))?name+', '+clock(at):name;
  parent.append(' ');
  const source=add(parent,href?'a':'span','source',label);
  if(href){
    source.href=href;source.target='_blank';source.rel='noopener noreferrer';
    if(Number.isFinite(Date.parse(at)))source.title=clock(at,true);
  }else source.dataset.review='true';
}
function quote(post){
  const value=[post?.reportExcerpt,post?.text,post?.content,post?.title].map(text).find(v=>/\p{L}/u.test(v));
  if(value)return '«'+value.slice(0,360).trimEnd()+(value.length>360?'…':'')+'»';
}
function headline(post){
  for(const value of [post?.reportExcerpt,post?.title,post?.text,post?.content]){
    for(const part of text(value).split(/[\n]|(?<=[.!?])\s/u)){
      const title=part.trim().replace(/^[\p{Extended_Pictographic}\uFE0F\u200D\p{Emoji_Modifier}!\s]+/u,'');
      if(/\p{L}/u.test(title))return title.length>100?title.slice(0,99).trimEnd()+'…':title;
    }
  }
}
function detail(post,labels){
  for(const line of (text(post.text)||text(post.content)).split(/[\n;]+/)){
    const colon=line.indexOf(':');
    if(colon<0)continue;
    const key=line.slice(0,colon).trim().toLocaleLowerCase('uk');
    const value=line.slice(colon+1).trim();
    if(labels.includes(key)&&value)return value.slice(0,360);
  }
}

function overview(doc,report,partial){
  const s=report.statistics,counts=s.origins;
  const start=report.filters.start,end=report.filters.end;
  const period=(start==null?'Увесь архів':clock(start*1000,true))+' — '+clock(end*1000,true)+' за київським часом';
  const totals=['Усього публікацій — '+count(s.posts)];
  if(counts && counts.general+counts.unknown+counts.dsns===s.posts){
    const unmarked=counts.unknown?' (без позначки джерела — '+count(counts.unknown)+')':'';
    totals.push('«Всі пости» — '+count(counts.general+counts.unknown)+unmarked,'«ДСНС ресурси» — '+count(counts.dsns));
  }
  const note=report.daily?.references.length?' Відкриті джерела доповнюють добірку й не змінюють показників архіву.':'';
  field(doc.querySelector('.period'),period+(partial?' · За завантаженими публікаціями':''));
  field(doc.querySelector('.totals'),totals.join(' · ')+'.'+note);
  const known=Number.isFinite(s.media_mentions_lower_bound)&&(!partial||s.media_articles>0);
  const mentions=s.media_mentions_lower_bound;
  field(doc.querySelector('.media-mentions .card-val'),known?
    (partial&&!mentions?'0 у вибірці':(partial?'≥ ':'')+mentions):'ЗМІ ще не визначено',!known);
  const topics=(report.daily_topics||report.topics||[]).map(t=>(topicLabels[t.topic]||'Інше')+' ('+t.count+')');
  const summary=doc.querySelector('.daily-topics');
  if(topics.length)field(summary,'Основні теми за кількістю публікацій — '+topics.join(', ')+'.');
  else summary.remove();
}

function attributedQuote(post,name){
  if(!post||!name)return;
  const value=[post.text,post.content,post.title,post.reportExcerpt].map(text)
    .find(v=>v.includes(name));
  if(!value)return quote(post);
  const at=value.indexOf(name);
  const start=Math.max(0,at-150);
  const lead=value.slice(start,at);
  const boundary=Math.max(lead.lastIndexOf('. '),lead.lastIndexOf('\n'));
  const from=boundary>=0?start+boundary+1:start;
  const passage=value.slice(from,from+340).trim();
  return '«'+(from>0&&boundary<0?'…':'')+passage+(from+340<value.length?'…':'')+'»';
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
  if(!group.children.length){
    doc.querySelector('.top5-label').remove();
    group.remove();
  }
  const people=report.speakers||[],table=doc.querySelector('.spk-rating'),details=doc.querySelector('.speaker-details');
  if(!manual&&!people.length){
    table.remove();
    const heading=doc.querySelector('.speaker-heading');
    const statements=(report.daily?.statements||[]).map(id=>items.get(id)).filter(Boolean);
    if(!statements.length){
      heading.remove();
      details.remove();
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
    const tr=add(table.tBodies[0],'tr','spk-card');
    add(tr,'td','spk-name',person?.name);
    add(tr,'td','spk-pos',person?.role);
    add(tr,'td','spk-count',person?.count);
    const posts=(person?.ids||[]).map(id=>items.get(id)).filter(Boolean),first=posts[0];
    const attributed=report.citations?.get(first?.id)?.speaker;
    const statement=attributed?.[0]===person?.name?attributed:null;
    const line=add(details,'p','speaker-comment');
    const subject=statement?.[2]||headline(first);
    add(line,'strong','spk-row-val',endSentence(subject));
    // A general score excerpt may end before the named statement. Select
    // the passage that actually identifies this person, never a second speaker.
    let comment=statement?.[3]||attributedQuote(first,person?.name);
    if(comment?.startsWith('«'+subject)){
      const rest=comment.slice(subject.length+1,-1).trim();
      comment=rest?'«'+rest+'»':'';
    }
    if(manual||comment){
      line.append(' ');
      add(line,'span','spk-thesis',comment);
    }
    for(const post of posts)cite(line,post,true);
  }
  if(report.daily?.references.some(r=>r.speaker)){
    const note=doc.createElement('p');note.className='note';
    note.textContent='Кількість публікацій про кожного спікера враховує матеріали архіву та окремо перевірені джерела без повторів.';
    table.after(note);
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
  const summary=doc.querySelector('.inno-summary');
  if(examples.length){
    const topics=new Set(examples.map(({entry})=>entry.task).filter(Boolean)
      .map(task=>task.replace(/[.]$/u,'').replace(/^[А-ЯІЇЄҐ]/u,c=>c.toLocaleLowerCase('uk'))));
    const focus=[...topics].slice(0,3).join(', ');
    field(summary,manual?null:focus?'Основні завдання — '+focus+'.':
      'Кількість публікацій про рятувальні технології у добірці — '+examples.length+'.');
  }else{
    summary.remove();
    tech.previousElementSibling.remove();
  }
  for(const {post,entry} of examples){
    const p=add(tech,'p','inno-card');
    if(entry.location)add(p,'strong','inno-country',endSentence(entry.location)+' ');
    add(p,'strong','inno-title',endSentence(entry.title));
    if(manual||entry.summary&&entry.summary!=='«'+entry.title+'»'){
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
    if(post)cite(p,post);
  }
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
    if(post)cite(p,post);
  }
  const section=aid.closest('.sheet');
  if(!aid.children.length)aid.previousElementSibling.remove();
  if(!examples.length&&!aid.children.length)section.remove();
  else if(!examples.length||!aid.children.length){
    const title=section.querySelector('.section-title');
    title.lastChild.textContent=examples.length?'Рятувальні технології':'Допомога рятувальникам';
    section.querySelector('h3')?.remove();
  }
}

const platformNames=new Map(Object.entries({telegram:'Telegram',facebook:'Facebook',instagram:'Instagram',x:'X',threads:'Threads',
  youtube:'YouTube',tiktok:'TikTok',vk:'VK',ok:'OK',rss:'RSS',website:'Сайти',mailru:'Mail.ru',rutube:'RuTube',
  whatsapp:'WhatsApp',max:'MAX',gdelt:'GDELT',wordpress:'WordPress'}));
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
  let total=0,hasFloor=partial;
  for(const key of platforms){
    const row=byPlatform.get(key)||{};
    const tr=add(body,'tr','sm-platform-card');
    add(tr,'td','sm-platform-head',platformNames.get(key)||key||'Інші джерела');
    add(tr,'td','sm-total',manual?null:(partial?'≥ ':'')+count(row.posts));
    if(!manual)total+=row.posts;
    const latest=items.get(row.last_post_id),at=latest?.published_at||latest?.publishedAt;
    const recent=add(tr,'td','sm-recent');
    if(latest&&Number.isFinite(Date.parse(at))){
      const stamp=new Date(at).toLocaleString('uk-UA',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',timeZone:'Europe/Kyiv'});
      const href=safeUrl(latest.url);
      const link=add(recent,href?'a':'span','latest-post',stamp);
      if(href){link.href=href;link.target='_blank';link.rel='noopener noreferrer';}
      link.title=[text(latest.source_name),clock(at,true)].filter(Boolean).join(' · ');
    }else field(recent,manual?null:'Час уточнюється',true);
    const measures=[];
    for(const [key,label] of [['views','Перегляди'],['likes','Реакції'],['comments','Коментарі'],['shares','Поширення']]){
      const stat=row[key];
      if(!stat?.known)continue;
      const floor=partial||stat.lower_bound||stat.known<row.posts;
      // A lower bound of zero conveys no evidence about the missing posts.
      if(floor&&!stat.total)continue;
      if(floor)hasFloor=true;
      measures.push(label+' — '+(floor?'≥ ':'')+count(stat.total));
    }
    const publisher=text(latest?.source_name)||text(latest?.sourceName);
    const evidence=measures.join('. ')||(publisher?'Останнє джерело — '+publisher:'');
    field(add(tr,'td','sm-metrics'),manual?null:evidence||'Показники не надано',!evidence);
  }
  if(manual)field(info,null);
  else if(platforms.length){
    const tr=add(table.createTFoot(),'tr');
    add(tr,'th','','Разом').scope='row';
    add(tr,'td','sm-grand-total',(partial?'≥ ':'')+count(total));
    const note=add(tr,'td','sm-scope',partial?'За завантаженими матеріалами':'За звітний період');
    note.colSpan=2;
    const legend=hasFloor?' Знак ≥ позначає мінімальне підтверджене значення.':'';
    field(info,'Час останніх публікацій зазначено за Києвом. У таблиці враховано лише платформи, з яких надійшли матеріали.'+legend);
  }else{
    table.remove();
    field(info,partial?'Триває завантаження публікацій за звітний період.':'У межах звітного періоду архів не містить публікацій.',true);
  }
  const reach=doc.querySelector('.reach');
  const known=Number.isFinite(report.statistics.reach_lower_bound);
  if(!known&&!manual){
    reach.remove();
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
  if(known){
    tonePlot(plots,'general','Загальний тон текстів',
      'Оцінено '+count(known)+' із '+count(s.posts)+' ('+share(known,s.posts)+')',distribution(general),known);
    const rest=general.unclassified?' Без оцінки загального тону — '+count(general.unclassified)+'.':'';
    const extra=general.supplemental;
    const detail=Number.isInteger(extra)&&extra>0&&extra<=known
      ?' За заголовком або фрагментами тексту оцінено '+count(extra)+' із '+count(known)+' матеріалів із визначеним тоном.':'';
    field(doc.querySelector('.tone-note'),describeTone(general,known)+detail+rest);
  }else if(manual)field(doc.querySelector('.tone-note'),null);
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
    service.push('TypeSafe ще не надав результатів для цієї вибірки. Кількість публікацій — '+count(s.posts)+'.');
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
  if(!manual&&!flags.length)doc.querySelector('.pn-priority').remove();
  else field(doc.querySelector('.pn-priority'),manual?null:flags.join(' '));
}

function feedback(doc,report,items,analysis,manual){
  const e=report.evidence,crises=new Set([...(e.critical||[]),...(e.complaints||[]),...(e.publicComplaints||[])]);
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
    add(p,'strong','',complaint?'Скарга, позиція автора. ':'Критичне повідомлення. ');
    add(p,'span','crisis-quote',quote(post));
    if(info.length)add(p,'span','note',' '+info.join('. ')+'.');
    cite(p,post);
  }
}

function foreignMedia(doc,report,items,manual){
  const group=doc.querySelector('.foreign'),e=report.evidence;
  const civil=add(group,'ul','civil-list');
  for(const [key,cls,limit] of [['civilEmergencies','civil-notice',5],['civilResponse','enemy-card',2],['officialCorrections','prop-text',3]]){
    for(const id of rows(e[key]||[],manual,limit)){
      const post=items.get(id);
      if(!manual&&!post)continue;
      const line=add(civil,'li',cls);
      const official=key==='officialCorrections';
      if(official)add(line,'strong','','Офіційне спростування. ');
      add(line,'span','',report.citations?.get(id)?.civil||quote(post));
      if(post)cite(line,post);
    }
  }
  if(!manual&&(e.civilEmergencies?.length||e.civilResponse?.length)){
    const caveat=doc.createElement('p');
    caveat.textContent='Наведені повідомлення російських джерел потребують незалежної перевірки.';
    civil.before(caveat);
  }
  if(!civil.children.length){
    group.previousElementSibling.remove();
    group.remove();
  }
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
  doc.querySelector('.doc-logo').src=new URL('./report-templates/dsns-emblem.svg',location.href).href;
  if(manual){
    for(const el of doc.querySelectorAll('.period,.totals,.media-mentions .card-val,.daily-topics'))field(el,null);
  }else overview(doc,report,partial);
  eventsAndSpeakers(doc,report,items,manual);
  rescue(doc,report,items,analysis,manual);
  platformTable(doc,report,items,manual,partial);
  tone(doc,report.statistics,manual);
  feedback(doc,report,items,analysis,manual);
  foreignMedia(doc,report,items,manual);
  [...doc.querySelectorAll('.section-no')].forEach((el,i)=>field(el,(i+1)+'.'));
  return doc;
}
export function cleanTemplate(doc,template){return render(doc,template,null,{items:[]});}
export function fillReport(doc,template,report,snapshot,analysis){return render(doc,template,report,snapshot,analysis);}
