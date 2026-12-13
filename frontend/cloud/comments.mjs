import {originalCommentUrl} from './workspace-data.mjs';
import {hasDirectMention} from './dsns-mentions.mjs';

// Direct mentions and discussion context are independent.
const normalized=value=>String(value||'').normalize('NFC').toLowerCase()
  .replace(/[\u00ad\u200b-\u200d\ufeff]/gu,'').replace(/\s+/gu,' ');
const bounded=source=>new RegExp('(?<![\\p{L}\\p{N}_])(?:'+source+')(?![\\p{L}\\p{N}_])','u');
const leaders=[
  ['андр(?:[іе]й|[іе][яю]|ієм|еем)|andr(?:ii|iy|ei|ey)','даник|danyk|danik'],
  ['віталі(?:й|я|ю|єм)|витали(?:й|я|ю|ем)|vital(?:ii|iy|y)','м[иі]ронюк|m[yi]ron[yi]uk'],
  ['володимир(?:а|у|ом|ові)?|владимир(?:а|у|ом)?|volodymyr|vladimir','демчук|demchuk'],
  ['олексі(?:й|я|ю|єм)|алексе(?:й|я|ю|ем)|oleks(?:ii|iy)|alex(?:ei|ey)','м[іи]гр[іи]н|m[yi][gh]rin'],
  ['роман(?:а|у|ом|ові)?|roman','примуш|prymush|primush']
];
const lastName=last=>'(?:'+last+')(?:а|у|ом|ем|ові|еві|е)?';
const surname=bounded(leaders.map(([,last])=>lastName(last)).join('|'));
const fullName=bounded(leaders.flatMap(([first,last])=>[
  '(?:'+first+')[ _-]+'+lastName(last),lastName(last)+'[ _-]+(?:'+first+')'
]).join('|'));
const role='(?:голов[аиіоу]|головою|очільник[а-яіїє]{0,3}|керівництв[а-яіїє]{1,2}|керівник[а-яіїє]{0,3}|'+
  'начальник[а-яіїє]{0,3}|глав[аыеу]|главой|руководств[а-я]{1,2}|руководител[а-я]{1,3}|head|chief|leadership)';
const agency='(?:(?:гу |у )?д[сc][нh][сc]|гсчс|dsns|державної служби україни з надзвичайних ситуацій)';
const office=bounded(role+' (?:of (?:the )?)?'+agency+'|'+agency+'(?: україни)?[ ,:–—-]+(?:її |його |их )?'+role);
const latin=/(?<![\p{L}\p{N}_.])dsns(?:_?(?:ukraine|ua|official|telegram))?(?![\p{L}\p{N}_]|\.[a-z])/u;
const plain=text=>text.replace(/https?:\/\/\S+/gu,' ');
const profile=/(?:^|\s)https?:\/\/(?:www\.)?threads\.(?:net|com)\/@dsns_ukraine(?:[/?#]|$)/u;
const service=text=>hasDirectMention(text)||latin.test(plain(text))||profile.test(text);
export function commentTopic(row){
  const text=normalized(row.text),body=plain(text);
  const direct=service(text);
  if(fullName.test(body)||(surname.test(body)&&(direct||service(normalized(row.post_text))))||
     (direct&&office.test(body)))return 2;
  return direct?1:0;
}
// Compute only once per immutable row. A refreshed version is a new object.
const scores=new WeakMap();
function topic(row){
  if(!scores.has(row))scores.set(row,commentTopic(row));
  return scores.get(row);
}
function rank(level,platform){return level?level+(platform==='threads'?2:0):0;}
const staffRole="(?:працівни|співробітни|рятувальни|пожежни|речни|представни|інспектор|психолог|прес-?офіцер|прес-секретар|офіцер|фахів|парамедик|піротехнік|воді[йя]|сапер|фельдшер|начальни|очільни|голова|керівни|диспетчер|сотрудни|спасател|пожарн|представител|пресс-секретар)[а-яіїєёґ]{0,9}";
const speechVerb="(?:сказа|кажуть|каже|говори|розпові|розказа|поясни|заяви|вислови|прокоментува|зазначи|наголоси|повідоми|зверну|поділи|написа|відпові|розповіда|поясню|заявля|коменту|рассказа|объясни|отмети|сообщи|прокомментирова)[а-яіїєёґ]{0,8}";
const speechNoun="(?:інтерв[’‘ʼ'`]?ю|интервью|брифінг|брифинг|словами|слова|коментар|висловлювання|вислів|заява|звернення|виступ|цитата|комментарий|заявление)";
const speaker='(?:'+bounded(staffRole).source+'(?: (?:гу|управління|служби|підрозділу|частини|загону)){0,3} '+
  bounded(agency).source+'|'+bounded('дснсів[а-яіїє]{1,5}').source+')';
const gap='[^.!?;:]{0,48}';
const staffSpeech=new RegExp([
  speaker+gap+bounded(speechVerb).source,
  speaker+'[^.!?;:]{0,35}: *[«“"„]',
  bounded(speechVerb+'|'+speechNoun).source+gap+speaker,
  bounded(agency).source+' *: *'+bounded(staffRole).source+gap+bounded(speechVerb).source
].join('|'),'u');
const reactions=new WeakMap();
export function isStaffReaction(row){
  if(row.platform==='reddit')return false;
  if(!reactions.has(row)){
    const post=normalized(row.post_text);
    reactions.set(row,row.staff_statement===true||(service(post)&&staffSpeech.test(plain(post))));
  }
  return reactions.get(row);
}
const relevance=row=>topic(row)||(isStaffReaction(row)?1:0);
const priority=row=>rank(relevance(row),row.platform);


const names={threads:'Threads',telegram:'Telegram',youtube:'YouTube',facebook:'Facebook',instagram:'Instagram',reddit:'Reddit',rss:'Сайти',wordpress:'WordPress',x:'X',tiktok:'TikTok',vk:'VK',ok:'OK',max:'MAX',rutube:'RuTube',yandex:'Yandex',disqus:'Disqus'};
const fold=v=>String(v||'').toLocaleLowerCase('uk-UA');
const kyivDate=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Kyiv'});
const time=v=>{const n=Date.parse(v);return Number.isFinite(n)?n:-Infinity;};
const day=v=>v&&Number.isFinite(time(v))?kyivDate.format(new Date(v)):'';
const publicationTime=row=>{const published=time(row.published_at);return Number.isFinite(published)?published:time(row.collected_at);};
const newest=(a,b)=>publicationTime(b)-publicationTime(a)||String(a.id).localeCompare(String(b.id));
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n;}
function link(label,url,platform){const n=el('a','comment-link',label);const valid=originalCommentUrl(platform,url);if(!valid)return el('span','',label);n.href=valid;n.target='_blank';n.rel='noopener noreferrer';return n;}
export function matches(row,f){
  const stamp=publicationTime(row),date=Number.isFinite(stamp)?kyivDate.format(stamp):'';
  return (!f.topic||(f.topic==='staff'?isStaffReaction(row):relevance(row)>=Number(f.topic)))&&(!f.platform||row.platform===f.platform)&&(!f.source||row.source_id===f.source)&&(!f.post||row.post_id===f.post)&&
    (!f.from||date>=f.from)&&(!f.to||date<=f.to)&&(!f.sentiment||row.sentiment===f.sentiment)&&
    (!f.query||fold([row.text,row.author,row.post_text,row.source_name].join(' ')).includes(fold(f.query)));
}
function pageRank(page,f){
  let score=0;
  for(const platform of page.platforms){
    if(f.platform&&f.platform!==platform)continue;
    const level=page.dsns_priority?.[platform];
    if((level===1||level===2)&&level>=(f.topic==='staff'?1:Number(f.topic||1)))score=Math.max(score,rank(level,platform));
  }
  return score;
}
export function candidatePages(catalog,f){
  const recent=catalog.pages.filter(p=>(!f.platform||p.platforms.includes(f.platform))&&
    (!f.source||p.sources.includes(f.source))&&(!f.post||p.posts.includes(f.post))&&
    (!f.from||day(p.last)>=f.from)&&(!f.to||day(p.first)<=f.to))
    .sort((a,b)=>time(b.last)-time(a.last));
  if(recent.length<2||f.post)return recent;
  // Hints never exclude a shard. Older catalogs don't have them. Always keep
  // a fresh page, then make room for relevant replies and underrepresented feeds.
  const preferred=new Set(),covered=new Set();
  function add(p){
    if(!p)return;
    preferred.add(p);
    for(const platform of p.platforms)covered.add(platform);
  }
  if(!f.topic)add(recent[0]);
  const cutoff=f.topic?-Infinity:time(recent[0].last)-7*86400000;
  const picks=new Map();
  for(const p of recent){
    if(time(p.last)<cutoff)break;
    const score=pageRank(p,f);
    if(score&&!picks.has(score))picks.set(score,p);
  }
  const hits=[...picks.keys()].sort((a,b)=>b-a);
  for(const score of hits.slice(0,2))add(picks.get(score));
  if(!f.platform&&!covered.has('threads'))add(recent.find(p=>p.platforms.includes('threads')));
  if(!f.platform&&!f.topic){
    for(const p of recent){
      if(preferred.size>=4||time(p.last)<cutoff)break;
      if(p.platforms.some(platform=>!covered.has(platform)))add(p);
    }
  }
  for(const score of hits.slice(2))add(picks.get(score));
  if(f.topic){
    // Search all matching-index pages first, then scan legacy/unmarked pages.
    for(const p of recent)if(pageRank(p,f))add(p);
  }
  return [...preferred,...recent.filter(p=>!preferred.has(p))];
}

export function groupComments(rows){
  const groups=new Map();
  for(const row of rows){
    if(!groups.has(row.post_id))groups.set(row.post_id,{post:row,comments:new Map()});
    groups.get(row.post_id).comments.set(row.id,row);
  }
  return [...groups.values()].map(g=>{
    const comments=[...g.comments.values()];
    return {...g,comments,score:comments.reduce((best,r)=>Math.max(best,priority(r)),0)};
  }).sort((a,b)=>b.score-a.score);
}
export function threadOrder(rows){
  const byId=new Map(rows.map(r=>[r.id,r])),children=new Map(),seen=new Set(),out=[];
  for(const row of rows){const parent=byId.has(row.parent_id)&&row.parent_id!==row.id?row.parent_id:null;
    if(!children.has(parent))children.set(parent,[]);children.get(parent).push(row);}
  // Bubble a matching reply's rank to its branch. Render parents before
  // children even when a nested mention is the reason a branch comes first.
  const levels=new Map();
  for(const row of rows){
    const level=relevance(row);
    let current=row;
    while(current&&level>(levels.get(current.id)||0)){
      levels.set(current.id,level);
      current=byId.get(current.parent_id);
    }
  }
  if(levels.size)for(const siblings of children.values())
    siblings.sort((a,b)=>(levels.get(b.id)||0)-(levels.get(a.id)||0));
  function visit(start){const stack=[{row:start,depth:0}];while(stack.length){
    const {row,depth}=stack.pop();if(seen.has(row.id))continue;seen.add(row.id);out.push({row,depth:Math.min(depth,4)});
    const nested=children.get(row.id)||[];for(let i=nested.length-1;i>=0;i--)stack.push({row:nested[i],depth:depth+1});}}
  for(const row of children.get(null)||[])visit(row);
  for(const row of rows)visit(row); // Defensive cycle handling; never lose a comment.
  return out;
}

export function sameCommentPages(a,b){
  return a.length===b.length&&a.every((p,i)=>p.sha256===b[i].sha256);
}

function commentLoading(){
  const notice=el('div','feed-sync-notice comments-sync-notice');
  const copy=el('div','feed-sync-copy');
  const label=el('span');label.setAttribute('role','status');
  const progress=el('progress');progress.setAttribute('aria-label','Завантаження коментарів');
  copy.append(label);notice.append(copy,progress);notice.hidden=true;
  return {node:notice,show(text){notice.hidden=false;label.textContent=text;},hide(){notice.hidden=true;label.textContent='';}};
}
function commentSection(){
  const section=el('section','cloud-comments');
  section.append(el('h1','page-header__title','Коментарі'));
  return section;
}

export function createComments(drive){
  let main=null,catalog=null,epoch=0,loading=false,refreshing=false,rendered=false,pages=[],offset=0,shown=0,list,summary,more,loader,filters={},pagingObserver=null,pageFailed=false;
  const moreLabel='Завантажити наступні коментарі';
  const disconnectPaging=()=>{pagingObserver?.disconnect();pagingObserver=null;};
  const cache=new Map(),selectedRows=new Map(),visibleLimits=new Map(),loadedPages=new Set(),pendingRefresh=new Set();
  const alive=()=>main?.isConnected&&location.hash==='#/comments';
  function comment(row,depth,groupPlatform){
    const node=el('div','comment-row'+(depth?' comment-row--reply':''));node.id='comment-'+row.id;
    node.style.marginLeft=(depth*18)+'px';
    const body=el('div','comment-row__body');node.append(body);
    const meta=el('div','comment-post-card__meta');
    const level=topic(row);
    if(level){
      node.className+=level===2?' comment-row--leadership':' comment-row--dsns';
      meta.append(el('span','comment-topic-badge',level===2?'Керівництво ДСНС':'Згадка ДСНС'));
    }
    if(isStaffReaction(row)){
      node.className+=' comment-row--staff';
      meta.append(el('span','comment-topic-badge','Реакція на слова працівника ДСНС'));
    }
    meta.append(el('strong','',row.author||'Автор не вказаний'));
    const published=Number.isFinite(time(row.published_at)),stamp=published?row.published_at:row.collected_at;
    if(Number.isFinite(time(stamp)))meta.append(el('time','',(published?(row.published_at_precision==='approximate'?'Приблизно ':''):'Зібрано: ')+new Date(stamp).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'})));
    body.append(meta,el('p','comment-row__text',row.text));
    if(row.parent_id){const parent=el('a','','↳ Відповідь на коментар');parent.href='#comment-'+row.parent_id;
      parent.onclick=e=>{e.preventDefault();const target=document.getElementById('comment-'+row.parent_id);if(target)target.scrollIntoView({block:'center'});else {visibleLimits.set(row.post_id,Infinity);draw();document.getElementById('comment-'+row.parent_id)?.scrollIntoView({block:'center'});}};body.append(parent);}
    const footer=el('div','comment-post-card__meta');
    if(row.url)footer.append(link('Оригінал коментаря',row.url,row.platform||groupPlatform));
    if(Number.isInteger(row.likes))footer.append(el('span','','Реакції: '+row.likes));
    body.append(footer);
    return node;
  }
  function card(group){
    const row=group.post,node=el('article','comment-post-card');node.dataset.postId=row.post_id;
    const meta=el('div','comment-post-card__meta');
    const open=el('button','post-reader-open',document.documentElement?.lang==='en'?'Open post':'Відкрити пост');
    open.type='button';
    open.setAttribute('aria-haspopup','dialog');
    open.argusPost={id:row.post_id,platform:row.platform,sourceName:row.source_name,
      text:row.post_text,url:row.post_url,textMayBeTruncated:true};
    meta.append(el('strong','',row.source_name||'Допис'),el('span','comment-platform-badge',names[row.platform]||row.platform),open);
    node.append(meta,el('p','comment-row__text',row.post_text));
    const title=el('h2','comment-discussion-title','Коментарі ('+group.comments.length+')');node.append(title);
    const discussion=el('div','comment-discussion'),ordered=threadOrder(group.comments),limit=visibleLimits.get(row.post_id)||100;
    discussion.append(...ordered.slice(0,limit).map(({row,depth})=>comment(row,depth,group.post.platform)));node.append(discussion);
    if(ordered.length>limit){const expand=el('button','comments-load-more','Показати ще '+Math.min(100,ordered.length-limit)+' коментарів');
      expand.onclick=()=>{visibleLimits.set(row.post_id,limit+100);node.replaceWith(card(group));};node.append(expand);}
    if(!filters.post){const focus=el('button','comments-load-more','Відкрити все обговорення');focus.onclick=()=>{filters={post:row.post_id};render();};node.append(focus);}
    return node;
  }
  function draw(){
    // Only anchor when the reader has scrolled into the list. At the top, show
    // newly loaded comments rather than anchoring a formerly first card.
    const scroller=main.closest('.dashboard-shell__wrapper');
    const viewportTop=scroller?.getBoundingClientRect().top??0;
    const anchor=(scroller?.scrollTop??globalThis.window?.scrollY??0)>80
      ?[...list.querySelectorAll('.comment-row')].find(n=>n.getBoundingClientRect().top>=viewportTop):null;
    const top=anchor?.getBoundingClientRect().top;
    const groups=groupComments([...selectedRows.values()].sort(newest));
    list.replaceChildren(...groups.map(card));
    if(anchor){const replacement=document.getElementById(anchor.id);if(replacement){
      const delta=replacement.getBoundingClientRect().top-top;
      if(scroller)scroller.scrollTop+=delta;else window.scrollBy(0,delta);
    }}
    return groups.length;
  }
  function paintResults(){
    const groups=draw();
    let mentioned=0,leaders=0,staff=0;
    for(const row of selectedRows.values()){
      const level=topic(row);
      if(relevance(row))mentioned++;
      if(isStaffReaction(row))staff++;
      if(level===2)leaders++;
    }
    summary.textContent='Завантажено коментарів: '+shown+' · Дописів: '+groups+
      (mentioned?' · Про ДСНС: '+mentioned+(leaders?' (про керівництво: '+leaders+')':''):'')+
      (staff?' · Реакцій на висловлювання: '+staff:'')+
      (offset<pages.length?' · Є ще коментарі':'')+(shown>=1500?' · Вікно: до 1500 коментарів':'');
    more.hidden=offset>=pages.length&&!pageFailed;
    if(!shown&&!more.hidden)summary.textContent='У перевірених сторінках збігів немає. В архіві є ще сторінки.';
    if(!shown&&more.hidden)list.append(el('p','query-state',catalog.metrics?.comments?'Коментарів за цими умовами поки немає.':'Коментарі ще не надійшли.'));
  }
  function armPaging(){
    if(pagingObserver||more.hidden||typeof IntersectionObserver!=='function')return;
    const button=more,current=epoch;
    // A short first page is not permission to download the rest of the archive.
    // Load on entering the viewport from below; the button is always available.
    let outside=false;
    pagingObserver=new IntersectionObserver(entries=>{
      if(current!==epoch||!alive()){disconnectPaging();return;}
      for(const entry of entries){
        if(entry.target!==button)continue;
        if(!entry.isIntersecting){outside=true;continue;}
        if(outside&&!loading&&!button.hidden&&!pageFailed){outside=false;void next();}
      }
    },{root:main.closest('.dashboard-shell__wrapper'),rootMargin:'0px 0px 140px 0px'});
    pagingObserver.observe(button);
  }
  async function next({live=false}={}){
    if(loading||!alive())return;
    loading=true;pageFailed=false;more.disabled=true;const current=epoch;let scanned=0,painted=false;
    const startCount=shown;
    const pageBudget=live?3:(filters.topic||filters.query?6:4);
    // Later pages are non-blocking; do not mark already visible comments busy
    // (or put a large status/progress bar above them).
    if(shown)more.textContent=live?'Оновлюю коментарі…':'Завантажую наступні…';
    else {loader.show('Завантажую свіжі коментарі…');list.setAttribute('aria-busy','true');}
    try{
      // Fill a bounded window even when the first Drive page is very small.
      // The first successful page paints immediately; newer pages use the
      // catalog's timestamp bounds, not the order they happened to arrive.
      while(offset<pages.length&&scanned<pageBudget){
        const descriptor=pages[offset];let rows=cache.get(descriptor.sha256);
        if(live&&!pendingRefresh.has(descriptor.sha256))break;
        if(loadedPages.has(descriptor.sha256)){pendingRefresh.delete(descriptor.sha256);offset++;continue;}
        if(!rows){rows=await drive.readCommentsPage(descriptor);if(current!==epoch||!alive())return;
          cache.set(descriptor.sha256,rows);if(cache.size>12)cache.delete(cache.keys().next().value);}
        if(current!==epoch||!alive())return;
        offset++;scanned++;loadedPages.add(descriptor.sha256);pendingRefresh.delete(descriptor.sha256);
        let changed=false;
        for(const row of rows){
          const existing=selectedRows.get(row.id);
          if(existing&&(time(row.collected_at)<time(existing.collected_at)||
            (!live&&time(row.collected_at)===time(existing.collected_at))))continue;
          if(matches(row,filters)){selectedRows.set(row.id,row);changed=true;}
          else if(existing){selectedRows.delete(row.id);changed=true;}
        }
        // Keep the existing bounded, pageable browser window.
        while(selectedRows.size>1500)selectedRows.delete(selectedRows.keys().next().value);
        shown=selectedRows.size;
        if(changed){
          loader.hide();list.setAttribute('aria-busy','false');paintResults();painted=true;
          if(!live&&(!Number.isInteger(descriptor.count)||(shown-startCount>=80&&
              (scanned>=3||filters.platform)&&!filters.topic)))break;
        }
      }
      if(!painted||more.hidden!==(offset>=pages.length))paintResults();
    }catch(e){if(current===epoch&&alive()){
      pageFailed=true;summary.textContent='Не вдалося завантажити наступні коментарі: '+e.message;more.hidden=false;
    }}
    finally{if(current===epoch){
      loading=false;more.disabled=false;
      more.textContent=pageFailed?'Спробувати ще раз':moreLabel;
      loader.hide();list.setAttribute('aria-busy','false');if(alive())armPaging();
    }}
  }
  function render(){
    if(!alive())return;disconnectPaging();epoch++;loading=false;refreshing=false;pageFailed=false;offset=0;shown=0;selectedRows.clear();visibleLimits.clear();loadedPages.clear();pendingRefresh.clear();
    const section=commentSection();
    const controls=el('div','filter-row');
    function input(label,key,type='text'){const n=el('input','form-input');n.type=type;n.value=filters[key]||'';n.placeholder=label;n.setAttribute('aria-label',label);n.onchange=()=>{filters[key]=n.value;render();};controls.append(n);}
    function select(label,key,options){const n=el('select','form-select');n.setAttribute('aria-label',label);n.add(new Option(label,''));for(const [v,t] of options)n.add(new Option(t,v));n.value=filters[key]||'';n.onchange=()=>{filters[key]=n.value;render();};controls.append(n);}
    input('Пошук у коментарях','query','search');select('Усі платформи','platform',Object.entries(names));
    select('Усі джерела','source',Object.entries(catalog?.sources||{}));input('Від дати','from','date');input('До дати','to','date');
    select('Будь-яка тональність','sentiment',[['positive','Позитивна'],['neutral','Нейтральна'],['negative','Негативна'],['unknown','Не оцінено']]);
    const reset=el('button','comments-load-more','Скинути фільтри');reset.onclick=()=>{filters={};render();};controls.append(reset);section.append(controls);
    const topics=el('div','comment-topics');
    topics.setAttribute('role','group');topics.setAttribute('aria-label','Згадки в коментарях');
    for(const [value,label] of [['','Усі коментарі'],['1','ДСНС і керівництво'],['2','Керівництво ДСНС'],['staff','Реакції на слова працівників ДСНС']]){
      const button=el('button','comment-topic-filter',label);
      button.type='button';button.dataset.topic=value;
      button.setAttribute('aria-pressed',String((filters.topic||'')===value));
      button.onclick=()=>{if((filters.topic||'')!==value){filters.topic=value;render();}};
      topics.append(button);
    }
    section.append(topics);
    if(filters.post)section.append(el('p','','Обговорення вибраного допису'));
    loader=commentLoading();summary=el('p','query-state__label');summary.setAttribute('role','status');list=el('div','cloud-comments__list');more=el('button','comments-load-more',moreLabel);more.type='button';more.hidden=true;more.onclick=()=>next();
    section.append(loader.node,summary,list,more);
    section.append(el('p','query-state__label','Показано зібрані коментарі. Обговорення може містити більше відповідей.'));
    main.replaceChildren(section);rendered=true;
    if(!catalog){summary.textContent='Хмарний модуль ще не опублікував індекс коментарів.';more.hidden=true;return;}
    pages=candidatePages(catalog,filters);void next();
  }
  async function mount(target){disconnectPaging();main=target;rendered=false;loading=false;refreshing=true;const current=++epoch;
      const section=commentSection(),initialLoader=commentLoading();
      section.append(initialLoader.node);main.replaceChildren(section);initialLoader.show('Завантажую коментарі…');
      try{const value=await drive.readCommentsCatalog();if(current!==epoch||!alive())return;catalog=value;render();}
      catch(e){if(current===epoch&&alive()){
        initialLoader.hide();
        const error=el('p','query-state','Коментарі тимчасово недоступні: '+e.message);error.setAttribute('role','alert');
        const retry=el('button','comments-load-more','Спробувати ще раз');retry.type='button';retry.onclick=()=>mount(target);
        section.append(error,retry);
      }}
      finally{if(current===epoch)refreshing=false;}}
  return {
    mount,
    async refresh(){if(!alive()||loading||refreshing)return;refreshing=true;const current=epoch;
      try{const value=await drive.readCommentsCatalog();if(current!==epoch||!alive()||loading)return;
        // A failed mount leaves only the error paragraph, even if the last
        // cached revision already matches this now-successful read.
        if(!rendered){catalog=value;render();return;}
        if(!value&&catalog)return; // Keep the last verified page if the index disappears during refresh.
        if(value?.revision!==catalog?.revision){
          const previous=catalog;catalog=value;
          if(!previous||!value){render();return;}
          const updated=candidatePages(catalog,filters);
          if(!sameCommentPages(previous.pages,value.pages)){
            const previousHashes=new Set(previous.pages.map(p=>p.sha256)),retained=new Set(updated.map(p=>p.sha256));
            for(const hash of pendingRefresh)if(!retained.has(hash))pendingRefresh.delete(hash);
            for(const p of updated)if(!previousHashes.has(p.sha256))pendingRefresh.add(p.sha256);
            // A newly collected reply can be on an old post or an unread shard.
            // Drain those changed pages first, including on later unchanged polls.
            pages=[...updated.filter(p=>pendingRefresh.has(p.sha256)),...updated.filter(p=>!pendingRefresh.has(p.sha256))];offset=0;
            for(const hash of loadedPages)if(!retained.has(hash))loadedPages.delete(hash);
          }
        }
        if(pendingRefresh.size)await next({live:true});
      }catch{/* A background index read cannot erase already verified comments. */}
      finally{if(current===epoch)refreshing=false;}},
    clear(){disconnectPaging();epoch++;main=null;catalog=null;rendered=false;cache.clear();loadedPages.clear();pendingRefresh.clear();selectedRows.clear();visibleLimits.clear();filters={};loading=false;refreshing=false;}
  };
}
