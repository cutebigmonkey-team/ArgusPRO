import {safeUrl} from './workspace-data.mjs';

const names={telegram:'Telegram',youtube:'YouTube',facebook:'Facebook',instagram:'Instagram',reddit:'Reddit',rss:'Сайти',wordpress:'WordPress',x:'X',threads:'Threads',tiktok:'TikTok',vk:'VK',ok:'OK',max:'MAX',disqus:'Disqus'};
const states={pending:'У черзі',success:'Перевірено',partial:'Частковий збір',auth_required:'Потрібен доступ',forbidden:'Доступ обмежено',rate_limited:'Пауза через ліміт',unsupported:'Адаптер недоступний',failed:'Помилка перевірки'};
const reasons={youtube_public_bounded_200:'Публічний збір без ключів: до 200 коментарів за перевірку',youtube_public_auth_required:'YouTube вимагає вхід для цього запиту',youtube_public_failed:'Публічний запит YouTube не завершився',youtube_public_forbidden:'YouTube обмежив публічний доступ',public_page_excerpt:'Коментарі з відкритої сторінки, можливі пропуски',public_comments_not_exposed:'Сторінка не віддає коментарі без входу',comments_disabled:'Коментарі вимкнено автором',telegram_user_session_required:'Telegram-парсер потребує авторизованої сесії',feed_excerpt_only:'Збережено лише коментарі, отримані зі стрічкою дописів',platform_comment_access_required:'Потрібен доступ до коментарів платформи',comment_adapter_not_available:'Збір коментарів цієї платформи ще не реалізовано',wordpress_post_endpoint_not_found:'На сторінці не знайдено WordPress API коментарів',robots_denied:'Сайт забороняє автоматичне читання'};
const fold=v=>String(v||'').toLocaleLowerCase('uk-UA');
const day=v=>v?new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Kyiv'}).format(new Date(v)):'';
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n;}
function link(label,url){const n=el('a','comment-link',label);const valid=safeUrl(url);if(!valid)return el('span','',label);n.href=valid;n.target='_blank';n.rel='noopener noreferrer';return n;}
export function matches(row,f){
  const date=day(row.published_at||row.collected_at);
  return (!f.platform||row.platform===f.platform)&&(!f.source||row.source_id===f.source)&&(!f.post||row.post_id===f.post)&&
    (!f.from||date>=f.from)&&(!f.to||date<=f.to)&&(!f.sentiment||row.sentiment===f.sentiment)&&
    (!f.query||fold([row.text,row.author,row.post_text,row.source_name].join(' ')).includes(fold(f.query)));
}
export function candidatePages(catalog,f){return catalog.pages.filter(p=>(!f.platform||p.platforms.includes(f.platform))&&
  (!f.source||p.sources.includes(f.source))&&(!f.post||p.posts.includes(f.post))&&(!f.from||day(p.last)>=f.from)&&(!f.to||day(p.first)<=f.to))
  .sort((a,b)=>b.last.localeCompare(a.last));}

export function createComments(drive){
  let main=null,catalog=null,epoch=0,loading=false,pages=[],offset=0,shown=0,list,summary,more,filters={};
  const cache=new Map();
  const alive=()=>main?.isConnected&&location.hash==='#/comments';
  function card(row){
    const node=el('article','comment-post-card');node.id='comment-'+row.id;
    const meta=el('div','comment-post-card__meta');
    meta.append(el('strong','',row.author||'Автор не вказаний'),el('span','comment-platform-badge',names[row.platform]||row.platform),el('span','',row.source_name||''));
    const stamp=row.published_at||row.collected_at;
    if(stamp)meta.append(el('time','',(row.published_at?(row.published_at_precision==='approximate'?'Приблизно ':''):'Зібрано: ')+new Date(stamp).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'})));
    node.append(meta,el('p','comment-row__text',row.text));
    if(row.parent_id){const parent=el('a','','↳ Відповідь на коментар');parent.href='#comment-'+row.parent_id;
      parent.onclick=e=>{e.preventDefault();const target=document.getElementById('comment-'+row.parent_id);if(target)target.scrollIntoView({block:'center'});else {filters.post=row.post_id;render();}};node.append(parent);}
    const context=el('details','comment-post-card__footer');context.append(el('summary','','Вихідний допис'),el('p','',row.post_text));
    context.append(link('Відкрити допис',row.post_url));node.append(context);
    const footer=el('div','comment-post-card__meta');
    if(row.url)footer.append(link('Оригінал коментаря',row.url));
    if(Number.isInteger(row.likes))footer.append(el('span','','Реакції: '+row.likes));
    footer.append(el('span','',row.collection_status==='partial'?'Обговорення зібрано частково':'Збережено'));
    const thread=el('button','comments-load-more','Усі коментарі цього допису');thread.onclick=()=>{filters.post=row.post_id;render();};footer.append(thread);node.append(footer);
    return node;
  }
  async function next(){
    if(loading||!alive())return;loading=true;more.disabled=true;const current=epoch;let scanned=0;
    try{
      // Bound each interaction to three server-generated pages, never the archive.
      while(offset<pages.length&&scanned<3){
        const descriptor=pages[offset];let rows=cache.get(descriptor.sha256);
        if(!rows){rows=await drive.readCommentsPage(descriptor);cache.set(descriptor.sha256,rows);if(cache.size>12)cache.delete(cache.keys().next().value);}
        if(current!==epoch||!alive())return;
        offset++;scanned++;const selected=rows.filter(r=>matches(r,filters));
        list.append(...selected.map(card));shown+=selected.length;
        while(list.children.length>500)list.firstElementChild.remove();
        if(selected.length)break;
      }
      summary.textContent='У сховищі: '+(catalog.metrics?.comments||0)+' коментарів · Показано за фільтрами: '+shown+
        (offset<pages.length?' · Є наступні сторінки':catalog.metrics?.comments?' · Перегляд завершено':'')+
        (catalog.metrics?.statuses?.pending?' · Дописів у черзі перевірки: '+catalog.metrics.statuses.pending:'');
      more.hidden=offset>=pages.length;
      if(!shown&&more.hidden)list.append(el('p','query-state',catalog.metrics?.comments?'Коментарів за цими умовами поки немає.':'Коментарі ще не надійшли. Стан збору та обмеження платформ наведено нижче.'));
    }catch(e){if(current===epoch){summary.textContent='Не вдалося прочитати коментарі: '+e.message;more.hidden=false;}}
    finally{if(current===epoch){loading=false;more.disabled=false;}}
  }
  function render(){
    if(!alive())return;epoch++;loading=false;offset=0;shown=0;
    const section=el('section','cloud-comments');section.append(el('h1','page-header__title','Коментарі'));
    const controls=el('div','filter-row');
    function input(label,key,type='text'){const n=el('input','form-input');n.type=type;n.value=filters[key]||'';n.placeholder=label;n.setAttribute('aria-label',label);n.onchange=()=>{filters[key]=n.value;render();};controls.append(n);}
    function select(label,key,options){const n=el('select','form-select');n.setAttribute('aria-label',label);n.add(new Option(label,''));for(const [v,t] of options)n.add(new Option(t,v));n.value=filters[key]||'';n.onchange=()=>{filters[key]=n.value;render();};controls.append(n);}
    input('Пошук у коментарях','query','search');select('Усі платформи','platform',Object.entries(names));
    select('Усі джерела','source',Object.entries(catalog?.sources||{}));input('Від дати','from','date');input('До дати','to','date');
    select('Будь-яка тональність','sentiment',[['positive','Позитивна'],['neutral','Нейтральна'],['negative','Негативна'],['unknown','Не оцінено']]);
    const reset=el('button','comments-load-more','Скинути фільтри');reset.onclick=()=>{filters={};render();};controls.append(reset);section.append(controls);
    if(filters.post)section.append(el('p','','Обговорення вибраного допису'));
    summary=el('p','query-state__label','Завантаження коментарів…');summary.setAttribute('role','status');list=el('div','cloud-comments__list');more=el('button','comments-load-more','Завантажити наступні коментарі');more.onclick=next;
    section.append(summary,list,more);
    const health=el('details','comments-health');health.append(el('summary','','Стан збору за платформами'));
    health.open=Boolean(catalog&&!catalog.metrics?.comments);
    for(const row of catalog?.platforms||[])health.append(el('p','',(names[row.platform]||row.platform)+': '+(states[row.status]||row.status)+' — '+(reasons[row.reason]||row.reason||'Перевірку завершено')));
    section.append(health,el('p','query-state__label','Оцінки TypeSafe стосуються ставлення до ДСНС. Без підтвердженої оцінки — «Не оцінено». Доступні коментарі не є репрезентативною думкою населення.'));
    main.replaceChildren(section);
    if(!catalog){summary.textContent='Хмарний модуль ще не опублікував індекс коментарів.';more.hidden=true;return;}
    pages=candidatePages(catalog,filters);void next();
  }
  return {
    async mount(target){main=target;const current=++epoch;main.replaceChildren(el('p','query-state','Завантаження коментарів…'));
      try{const value=await drive.readCommentsCatalog();if(current!==epoch||!alive())return;catalog=value;render();}
      catch(e){if(current===epoch)main.replaceChildren(el('p','query-state','Коментарі тимчасово недоступні: '+e.message));}},
    async refresh(){if(!alive()||loading)return;const current=epoch;const value=await drive.readCommentsCatalog();if(current!==epoch||!alive())return;
      if(value?.revision!==catalog?.revision){catalog=value;render();}},
    clear(){epoch++;main=null;catalog=null;cache.clear();filters={};loading=false;}
  };
}
