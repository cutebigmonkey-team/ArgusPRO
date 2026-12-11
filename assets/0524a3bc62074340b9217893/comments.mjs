import {safeUrl} from './workspace-data.mjs';

const names={telegram:'Telegram',youtube:'YouTube',facebook:'Facebook',instagram:'Instagram',reddit:'Reddit',rss:'Сайти',wordpress:'WordPress',x:'X',threads:'Threads',tiktok:'TikTok',vk:'VK',ok:'OK',max:'MAX',rutube:'RuTube',yandex:'Yandex',disqus:'Disqus'};
const fold=v=>String(v||'').toLocaleLowerCase('uk-UA');
const kyivDate=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Kyiv'});
const time=v=>{const n=Date.parse(v);return Number.isFinite(n)?n:-Infinity;};
const day=v=>v&&Number.isFinite(time(v))?kyivDate.format(new Date(v)):'';
const publicationTime=row=>{const published=time(row.published_at);return Number.isFinite(published)?published:time(row.collected_at);};
const newest=(a,b)=>publicationTime(b)-publicationTime(a)||String(a.id).localeCompare(String(b.id));
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n;}
function link(label,url){const n=el('a','comment-link',label);const valid=safeUrl(url);if(!valid)return el('span','',label);n.href=valid;n.target='_blank';n.rel='noopener noreferrer';return n;}
export function matches(row,f){
  const stamp=publicationTime(row),date=Number.isFinite(stamp)?kyivDate.format(stamp):'';
  return (!f.platform||row.platform===f.platform)&&(!f.source||row.source_id===f.source)&&(!f.post||row.post_id===f.post)&&
    (!f.from||date>=f.from)&&(!f.to||date<=f.to)&&(!f.sentiment||row.sentiment===f.sentiment)&&
    (!f.query||fold([row.text,row.author,row.post_text,row.source_name].join(' ')).includes(fold(f.query)));
}
export function candidatePages(catalog,f){return catalog.pages.filter(p=>(!f.platform||p.platforms.includes(f.platform))&&
  (!f.source||p.sources.includes(f.source))&&(!f.post||p.posts.includes(f.post))&&(!f.from||day(p.last)>=f.from)&&(!f.to||day(p.first)<=f.to))
  .sort((a,b)=>time(b.last)-time(a.last));}

export function groupComments(rows){
  const groups=new Map();
  for(const row of rows){
    if(!groups.has(row.post_id))groups.set(row.post_id,{post:row,comments:new Map()});
    groups.get(row.post_id).comments.set(row.id,row);
  }
  return [...groups.values()].map(g=>({...g,comments:[...g.comments.values()]}));
}
export function threadOrder(rows){
  const byId=new Map(rows.map(r=>[r.id,r])),children=new Map(),seen=new Set(),out=[];
  for(const row of rows){const parent=byId.has(row.parent_id)&&row.parent_id!==row.id?row.parent_id:null;
    if(!children.has(parent))children.set(parent,[]);children.get(parent).push(row);}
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
  function comment(row,depth){
    const node=el('div','comment-row'+(depth?' comment-row--reply':''));node.id='comment-'+row.id;
    node.style.marginLeft=(depth*18)+'px';
    const body=el('div','comment-row__body');node.append(body);
    const meta=el('div','comment-post-card__meta');
    meta.append(el('strong','',row.author||'Автор не вказаний'));
    const published=Number.isFinite(time(row.published_at)),stamp=published?row.published_at:row.collected_at;
    if(Number.isFinite(time(stamp)))meta.append(el('time','',(published?(row.published_at_precision==='approximate'?'Приблизно ':''):'Зібрано: ')+new Date(stamp).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'})));
    body.append(meta,el('p','comment-row__text',row.text));
    if(row.parent_id){const parent=el('a','','↳ Відповідь на коментар');parent.href='#comment-'+row.parent_id;
      parent.onclick=e=>{e.preventDefault();const target=document.getElementById('comment-'+row.parent_id);if(target)target.scrollIntoView({block:'center'});else {visibleLimits.set(row.post_id,Infinity);draw();document.getElementById('comment-'+row.parent_id)?.scrollIntoView({block:'center'});}};body.append(parent);}
    const footer=el('div','comment-post-card__meta');
    if(row.url)footer.append(link('Оригінал коментаря',row.url));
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
    discussion.append(...ordered.slice(0,limit).map(({row,depth})=>comment(row,depth)));node.append(discussion);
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
    summary.textContent='Коментарів: '+shown+' · Дописів: '+groups+
      (offset<pages.length?' · Є ще коментарі':'')+(shown>=1500?' · Вікно: до 1500 коментарів':'');
    more.hidden=offset>=pages.length&&!pageFailed;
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
    // Later pages are non-blocking; do not mark already visible comments busy
    // (or put a large status/progress bar above them).
    if(shown)more.textContent=live?'Оновлюю коментарі…':'Завантажую наступні…';
    else {loader.show('Завантажую свіжі коментарі…');list.setAttribute('aria-busy','true');}
    try{
      // Scan at most three candidate pages when hard filters find nothing.
      // The first successful page paints immediately; newer pages use the
      // catalog's timestamp bounds, not the order they happened to arrive.
      while(offset<pages.length&&scanned<3){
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
          if(!live)break;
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
