// ARGUS_AI: server-owned history and verified SSE results. No provider secret here.
export function safeLink(value) {
  try {const u=new URL(value);return ['https:','http:'].includes(u.protocol)&&!u.username&&!u.password?u.href:'';} catch{return '';}
}

export function dateFilters(from,to) {
  const formatter=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/Kyiv',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
  const midnight=day=>{
    const desired=Date.parse(day+'T00:00:00Z');let value=desired;
    for(let i=0;i<3;i++){
      const p=Object.fromEntries(formatter.formatToParts(value).map(part=>[part.type,part.value]));
      value+=desired-Date.UTC(+p.year,+p.month-1,+p.day,+p.hour,+p.minute,+p.second);
    }
    return new Date(value).toISOString();
  };
  const result={};if(from)result.from=midnight(from);
  if(to)result.to=midnight(new Date(Date.parse(to+'T00:00:00Z')+86400000).toISOString().slice(0,10));
  return result;
}

export async function readEvents(body,onEvent,signal) {
  if(!body) throw new Error('Сервер не повернув потік відповіді.');
  const reader=body.getReader(),decoder=new TextDecoder();let pending='',done=false,total=0;
  try {
    while(true) {
      if(signal?.aborted) throw new DOMException('Скасовано','AbortError');
      const chunk=await reader.read();
      pending+=decoder.decode(chunk.value||new Uint8Array(),{stream:!chunk.done}).replace(/\r\n/g,'\n');
      total+=chunk.value?.length||0;
      if(total>2*1024*1024||pending.length>1024*1024) throw new Error('Відповідь перевищує допустимий розмір.');
      let boundary;
      while((boundary=pending.indexOf('\n\n'))>=0) {
        const frame=pending.slice(0,boundary);pending=pending.slice(boundary+2);
        const data=frame.split('\n').filter(line=>line.startsWith('data:')).map(line=>line.slice(5).trimStart()).join('\n');
        if(!data) continue;
        const event=JSON.parse(data);
        if(event.type==='error') throw new Error(event.code==='rate_limit'?'Ліміт AI-запитів вичерпано. Спробуйте пізніше.':'Запит не завершився. Повторіть його пізніше.');
        if(event.type==='done') done=true;
        onEvent(event);
      }
      if(chunk.done)break;
    }
    if(!done)throw new Error('З’єднання перервано до завершення відповіді.');
  } finally {await reader.cancel().catch(()=>{});reader.releaseLock();}
}

function el(tag,text='',className='') {const node=document.createElement(tag);node.textContent=text;if(className)node.className=className;return node;}
function button(text,click) {const node=el('button',text,'btn btn--secondary');node.type='button';node.onclick=click;return node;}

// Deliberately restricted Markdown: text, headings, emphasis, lists, tables and
// quotes. HTML, arbitrary URLs, images, iframes and script never become DOM markup.
export function markdown(target,text) {
  target.replaceChildren();const lines=String(text).split('\n');let table=null,list=null;
  const inline=(node,value)=>{
    for(const part of value.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)) {
      if(part.startsWith('**')&&part.endsWith('**'))node.append(el('strong',part.slice(2,-2)));
      else if(part.startsWith('`')&&part.endsWith('`'))node.append(el('code',part.slice(1,-1)));
      else node.append(document.createTextNode(part));
    }
  };
  for(const line of lines) {
    if(!line.trim()){table=null;list=null;continue;}
    if(/^\s*\|.*\|\s*$/.test(line)) {
      if(/^\s*\|[\s:|\-]+\|\s*$/.test(line))continue;
      if(!table){table=el('table');target.append(table);}
      const row=el('tr');for(const value of line.trim().slice(1,-1).split('|')){const cell=el('td');inline(cell,value.trim());row.append(cell);}table.append(row);continue;
    }
    table=null;
    const bullet=line.match(/^\s*(?:[-*]|\d+\.)\s+(.+)/);
    if(bullet){if(!list){list=el('ul');target.append(list);}const li=el('li');inline(li,bullet[1]);list.append(li);continue;}
    list=null;const heading=line.match(/^#{1,3}\s+(.+)/);const node=el(heading?'h3':line.startsWith('> ')?'blockquote':'p');
    inline(node,heading?heading[1]:line.replace(/^> /,''));target.append(node);
  }
}

export function createRagChat(request) {
  let host=null,conversation=null,controller=null,generation=0,snapshot=null,busy=false;
  let transcript,notice,history,form,field,send,from,to,platform,origin;
  const clear=()=>{generation++;controller?.abort();controller=null;conversation=null;snapshot=null;host=null;busy=false;};
  const update=value=>{snapshot=value;};
  const active=()=>host?.isConnected;
  async function refreshHistory(){
    const current=generation;
    try{const response=await request('/api/ai/conversations',{signal:controller?.signal});const data=await response.json();
      if(current!==generation||!active())return;history.replaceChildren(new Option('Нова розмова',''));
      for(const row of data.conversations||[])history.add(new Option(row.title,row.id));history.value=conversation||'';
    }catch(error){if(current===generation&&active())notice.textContent=error.message;}
  }
  function openPost(source){
    const record=snapshot?.items?.find(row=>row.id===source.post_id);
    const dialog=el('dialog','', 'rag-dialog');dialog.append(el('h3',record?.source_name||source.source_name||'Публікація ARGUS'));
    dialog.append(el('p',record?.text||source.quote));dialog.append(button('Закрити',()=>{dialog.close();dialog.remove();}));
    dialog.addEventListener('close',()=>dialog.remove(),{once:true});document.body.append(dialog);dialog.showModal();
  }
  function sources(target,rows){
    if(!rows?.length)return;const cards=el('div','','rag-sources');
    for(const row of rows){const card=el('article','','rag-source');card.append(el('strong',`[${row.number}] ${row.source_name||row.platform||'Джерело'}`));
      card.append(el('small',[row.origin,row.platform,row.published_at?new Date(row.published_at).toLocaleString('uk-UA'):'Час невідомий'].join(' · ')));
      card.append(el('blockquote',row.quote));const href=safeLink(row.url);
      if(href){const link=el('a','Першоджерело ↗');link.href=href;link.target='_blank';link.rel='noopener noreferrer';card.append(link);}
      card.append(button('Відкрити в ARGUS',()=>openPost(row)));cards.append(card);
    }target.append(cards);
  }
  function message(role,text,rows){const card=el('article','','rag-message '+(role==='user'?'rag-user':'rag-assistant'));
    card.append(el('strong',role==='user'?'Ви':'ARGUS_AI'));const body=el('div','','rag-markdown');markdown(body,text);card.append(body);sources(card,rows);transcript.append(card);return {card,body};}
  function filters(){const value=dateFilters(from.value,to.value);
    if(platform.value)value.platforms=[platform.value];if(origin.value)value.origins=[origin.value];return value;}
  async function submit(event){event.preventDefault();if(busy||!field.value.trim())return;
    const question=field.value.trim();field.value='';busy=true;send.disabled=true;history.disabled=true;
    const current=++generation;controller?.abort();controller=new AbortController();message('user',question);const reply=message('assistant','Шукаю в архіві ARGUS…');let text='';
    try{const response=await request('/api/ai/chat',{method:'POST',body:JSON.stringify({message:question,filters:filters(),conversation_id:conversation}),signal:controller.signal});
      await readEvents(response.body,event=>{if(current!==generation||!active())return;
        if(event.conversation_id)conversation=event.conversation_id;
        if(event.type==='status')notice.textContent=event.stage==='generating'?'DeepSeek аналізує дозволені фрагменти…':'Пошук у повному індексі…';
        if(event.type==='retrieval')notice.textContent=`Знайдено: ${event.matched_count}. Відібрано: ${event.examined_count}. Передано AI: ${event.external_count}.`;
        if(event.type==='delta'){text+=event.text;reply.body.textContent=text;}
        if(event.type==='done'){markdown(reply.body,event.content);sources(reply.card,event.sources);notice.textContent=`${event.mode==='deepseek'?'DeepSeek':'Архівні фрагменти'} · Знайдено: ${event.matched_count}`;
          if(event.statistics){const table=el('table');for(const group of event.statistics.groups||[]){const tr=el('tr');for(const val of [group.platform,group.origin,String(group.count)])tr.append(el('td',val));table.append(tr);}reply.card.append(table);}
        }
        transcript.scrollTop=transcript.scrollHeight;
      },controller.signal);
      if(current===generation)await refreshHistory();
    }catch(error){if(current===generation&&active()&&error.name!=='AbortError'){reply.body.textContent=error.message;notice.textContent='Відповідь не завершена.';}}
    finally{if(current===generation){busy=false;send.disabled=false;history.disabled=false;}}
  }
  async function mount(main){
    generation++;controller?.abort();controller=new AbortController();busy=false;host=main;main.replaceChildren();
    const layout=el('section','','rag-chat');layout.append(el('h1','ARGUS_AI'),el('p','Запитуйте про зібрані матеріали. Відповіді містять перевірені фрагменти та першоджерела.'));
    const controls=el('div','','rag-controls');history=el('select');history.setAttribute('aria-label','Історія діалогів');history.add(new Option('Нова розмова',''));
    const newChat=button('Нова розмова',()=>{generation++;controller?.abort();controller=new AbortController();conversation=null;transcript.replaceChildren();history.value='';busy=false;send.disabled=false;history.disabled=false;notice.textContent='';});controls.append(history,newChat);
    history.onchange=async()=>{if(busy)return;const current=++generation;controller?.abort();controller=new AbortController();conversation=history.value||null;transcript.replaceChildren();if(!conversation)return;
      try{const response=await request('/api/ai/conversations?id='+encodeURIComponent(conversation),{signal:controller.signal});const data=await response.json();if(current!==generation)return;for(const row of data.messages||[])message(row.role,row.content,row.sources);}
      catch(error){if(current===generation)notice.textContent=error.message;}};
    for(const [label,make] of [['Від',()=>{from=el('input');from.type='date';return from;}],['До',()=>{to=el('input');to.type='date';return to;}],['Платформа',()=>{platform=el('select');platform.add(new Option('Усі',''));for(const p of [...new Set((snapshot?.items||[]).map(r=>r.platform))].sort())platform.add(new Option(p,p));return platform;}],['Потік',()=>{origin=el('select');for(const [t,v] of [['Усі доступні',''],['Загальний','general'],['ДСНС','dsns']])origin.add(new Option(t,v));return origin;}]]){const wrapper=el('label',label);const control=make();control.setAttribute('aria-label',label);wrapper.append(control);controls.append(wrapper);}
    layout.append(controls);notice=el('p','','rag-status');notice.setAttribute('role','status');layout.append(notice);
    transcript=el('div','','rag-transcript');transcript.setAttribute('aria-live','polite');layout.append(transcript);
    form=el('form','','rag-compose');field=el('textarea');field.maxLength=4000;field.rows=3;field.required=true;field.setAttribute('aria-label','Запит до ARGUS_AI');field.placeholder='Що сталося сьогодні?';
    send=el('button','Надіслати','btn btn--primary');send.type='submit';form.append(field,send);form.onsubmit=submit;layout.append(form);main.append(layout);
    const current=generation;
    try{const response=await request('/api/ai/status',{signal:controller.signal});const state=await response.json();if(current!==generation)return;
      notice.textContent=`В індексі: ${state.index.indexed_documents}. У черзі: ${state.index.pending}. ${state.providers.configured?'DeepSeek налаштовано.':'DeepSeek не налаштовано; доступні архівні фрагменти.'}`;await refreshHistory();
    }catch(error){if(current===generation)notice.textContent=error.message;}
  }
  window.addEventListener('hashchange',()=>{if(host&&!host.isConnected){generation++;controller?.abort();busy=false;}});
  return {mount,clear,update};
}
