import {readKeywords,writeKeyword} from './drive.mjs';

const fold = text => text.normalize('NFC').toLowerCase();
function element(tag, text = '', className = '') {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = className;
  return el;
}
function button(text, action, style = 'secondary') {
  const el = element('button',text,'btn btn--sm btn--'+style);
  el.type = 'button';
  el.onclick = action;
  return el;
}

export function createKeywords() {
  let rows = [], selected = '', loaded = false, readError = '', saving = false, revision = 0;
  let updatePage, feedSelect;
  const selectedWord = () => rows.find(row => row.id === selected)?.word || '';
  function fillSelect(select) {
    select.replaceChildren(new Option('Усі пости без обмеження',''));
    for (const row of rows) select.add(new Option(row.word,row.id));
    select.value = selected;
    select.disabled = !rows.length;
    if (!rows.length) select.options[0].text = readError ? 'Не вдалося завантажити слова' :
      loaded ? 'Немає збережених слів' : 'Завантаження…';
  }
  function update(previousWord) {
    rows.sort((a,b) => a.word.localeCompare(b.word,'uk') || a.id.localeCompare(b.id));
    if (!selectedWord()) selected = '';
    updatePage?.();
    if (feedSelect?.isConnected) {
      fillSelect(feedSelect);
      if (previousWord !== selectedWord()) feedSelect.dispatchEvent(new Event('change'));
    }
  }
  async function refresh() {
    if (saving) return;
    const version = ++revision;
    try {
      const result = await readKeywords();
      if (version !== revision) return;
      const previous = selectedWord();
      rows = result;
      loaded = true;
      readError = '';
      update(previous);
    } catch (e) {
      if (version !== revision) return;
      readError = e.message;
      update(selectedWord());
    }
  }
  function mountSelect(select) {
    updatePage = null;
    feedSelect = select;
    select.onchange = () => { selected = select.value; };
    fillSelect(select);
  }
  function mount(main) {
    feedSelect = null;
    const page = element('section','','keyword-page');
    const styles = element('style',`
      #app-root .keyword-page{width:min(100%,1080px);margin-inline:auto;color:var(--text-primary);font-size:var(--argus-font-size,14px)}
      #app-root .keyword-page :is(h1,h2,p){margin:0}
      #app-root .keyword-page h2{font-size:1rem}
      #app-root .keyword-page p{color:var(--text-secondary);font-size:inherit;line-height:1.5}
      #app-root .keyword-page h1+p{margin:8px 0 18px}
      #app-root .keyword-page :is(form,.keyword-panel){
        display:grid;gap:12px;padding:clamp(12px,2vw,20px);border-radius:14px;
        border:1px solid var(--border-default);background:var(--graphite-raised,var(--bg-surface))
      }
      #app-root .keyword-page .keyword-panel{margin-top:14px}
      #app-root .keyword-page .keyword-panel[data-loading=true]::after{
        content:"";display:block;width:65%;height:12px;border-radius:6px;background:var(--graphite-hover);
        margin-bottom:52px;box-shadow:0 24px var(--graphite-hover),0 48px var(--graphite-hover)
      }
      #app-root .keyword-page .keyword-tools{gap:8px;min-width:0}
      #app-root .keyword-page .keyword-actions{display:flex;gap:6px;flex-wrap:wrap}
      #app-root .keyword-page .form-input{min-height:42px;padding:9px 12px;flex:1 1 12rem;background:var(--graphite-field,var(--bg-page));color:inherit;font-size:16px}
      #app-root .keyword-page .form-input::placeholder{color:var(--text-muted);opacity:1}
      #app-root .keyword-page :is(h2,.keyword-tools label){font-weight:650;margin-right:auto}
      #app-root .keyword-page .btn{min-height:38px;height:auto;white-space:normal;line-height:1.3}
      #app-root .keyword-page li{gap:10px;padding:9px 0}
      #app-root .keyword-page li:first-child{border-top:1px solid var(--border-default)}
      #app-root .keyword-page li:last-child{border-bottom:0;padding-bottom:0}
      #app-root .keyword-page li>span{font-weight:580;line-height:1.45;min-width:0;flex:1 1 12rem}
      #app-root .keyword-page p:empty,#app-root .keyword-page ul:empty{display:none}
      #app-root .keyword-page [aria-invalid=true]{border-color:var(--graphite-warning)}
      #app-root .keyword-page [role=alert]{color:var(--graphite-warning)}
      #app-root .keyword-page [role=status]{color:var(--graphite-status)}
      #app-root .keyword-page .keyword-pager{justify-content:center;gap:12px}
      #app-root .keyword-page .keyword-count{font-variant-numeric:tabular-nums;color:var(--text-secondary)}
      #app-root .keyword-page .keyword-tools a{color:var(--graphite-link);background:var(--graphite-selected);text-decoration:none}
      #app-root .keyword-page .keyword-tools a:hover{text-decoration:underline}
      #app-root .keyword-page .btn--ghost{color:var(--text-secondary)}
      #app-root .keyword-page .btn--ghost:hover{color:var(--graphite-warning);background:var(--graphite-hover)}
      @media(max-width:660px){
        #app-root .keyword-page .btn{min-height:44px;padding-inline:9px}
        #app-root .keyword-page .keyword-actions{width:100%}
        #app-root .keyword-page .keyword-actions .btn{flex:auto}
        #app-root .keyword-page li>span{flex-basis:100%}
        #app-root .keyword-page .keyword-tools .form-input{flex:1 1 8rem}
      }
    `);
    const title = element('h1','Ключові слова','page-header__title');
    const help = element('p','Додайте слово або фразу, щоб знаходити публікації за заголовком і текстом.');
    const form = element('form');
    const input = element('input','','form-input');
    input.id = 'keyword-editor';
    input.maxLength = 120;
    input.placeholder = 'Наприклад, сильний вітер';
    input.setAttribute('aria-describedby','keyword-limit keyword-feedback');
    const label = element('label','Слово або фраза');
    label.htmlFor = input.id;
    const limit = element('span','До 120 символів','keyword-count');
    limit.id = 'keyword-limit';
    const submit = element('button','Додати','btn btn--primary');
    submit.type = 'submit';
    let editing = null;
    function edit(row) {
      editing = row;
      input.value = row?.word || '';
      submit.textContent = row ? 'Зберегти' : 'Додати';
      limit.textContent = row ? 'Редагування · до 120 символів' : 'До 120 символів';
      cancel.hidden = !row;
      input.removeAttribute('aria-invalid');
      message.textContent = '';
      input.focus();
    }
    input.onkeydown = event => {
      if (event.key === 'Escape' && editing && !event.isComposing) {
        event.preventDefault();
        edit(null);
      }
    };
    input.oninput = () => {
      input.removeAttribute('aria-invalid');
      message.textContent = '';
    };
    const cancel = button('Скасувати',() => edit(null));
    cancel.hidden = true;
    const message = element('p');
    message.id = 'keyword-feedback';
    message.setAttribute('role','status');
    const list = element('ul','','cloud-keywords');
    const panel = element('section','','keyword-panel');
    const heading = element('h2','Збережені слова');
    heading.tabIndex = -1;
    const count = element('span','','keyword-count');
    count.setAttribute('aria-live','polite');
    const search = element('input','','form-input');
    search.type = 'search';
    search.maxLength = 120;
    search.placeholder = 'Пошук у списку';
    search.setAttribute('aria-label',search.placeholder);
    const pageSize = 50;
    let offset = 0, shown = [], wasLocked;
    const clear = button('Очистити пошук',() => {search.value='';search.oninput();search.focus();});
    search.oninput = () => {offset=0;render();};
    const pager = element('nav','','keyword-tools keyword-pager');
    pager.setAttribute('aria-label','Сторінки списку ключових слів');
    const move = delta => {offset+=delta;render();heading.focus();};
    const back = button('Попередня',()=>move(-pageSize));
    const next = button('Наступна',()=>move(pageSize));
    const range = element('span','','keyword-count');
    pager.append(back,range,next);
    async function save(row, word) {
      if (saving || !loaded || readError) return;
      message.setAttribute('role','alert');
      if (word !== null && (!word || rows.some(r => r.id !== row?.id && fold(r.word) === fold(word)))) {
        input.setAttribute('aria-invalid','true');
        message.textContent = word ? 'Таке ключове слово вже є.' : 'Введіть слово або фразу.';
        input.focus();
        return;
      }
      if (row && !rows.some(r => r.id === row.id && r.word === row.word)) {
        message.textContent = 'Слово вже змінено. Виберіть його зі списку ще раз.';
        return;
      }
      message.setAttribute('role','status');
      message.textContent = word === null ? 'Видаляємо…' : 'Зберігаємо…';
      saving = true;
      ++revision;
      const previous = selectedWord();
      updatePage?.();
      try {
        const saved = await writeKeyword(row?.id,word);
        rows = rows.filter(r => r.id !== saved.id);
        if (word !== null) rows.push(saved);
        if (word !== null || editing?.id === saved.id) edit(null);
        message.textContent = word === null ? 'Слово видалено.' : 'Слово збережено.';
      } catch (e) {
        message.setAttribute('role','alert');
        message.textContent = [403,404].includes(e.status) ? 'Для цієї зміни потрібне право редагувати файл у папці ARGUS.' :
          e.status === 401 ? 'Сеанс завершено. Увійдіть повторно.' :
          'Не вдалося підтвердити зміну. Оновіть сторінку, перш ніж повторити дію.';
      } finally {
        saving = false;
        update(previous);
        if (page.isConnected && document.activeElement===document.body) {
          (word === null && rows.length ? search : input).focus();
        }
      }
    }
    form.onsubmit = event => {
      event.preventDefault();
      save(editing,input.value.trim().normalize('NFC'));
    };
    function group(...children) {
      const row = element('div','','keyword-tools');
      row.append(...children);
      return row;
    }
    form.append(group(label,limit),group(input,submit,cancel),message);
    const notice = element('p');
    notice.setAttribute('aria-live','polite');
    const retry = button('Повторити',async () => {
      retry.disabled = true;
      notice.textContent = 'Оновлюємо список…';
      try {await refresh();} finally {retry.disabled = false;}
      if (!readError && page.isConnected) heading.focus();
    });
    const tools = group(search,clear);
    panel.append(group(heading,count),tools,group(notice,retry),list,pager);
    function render() {
      const locked = saving || !loaded || Boolean(readError);
      input.disabled = submit.disabled = cancel.disabled = locked;
      form.setAttribute('aria-busy',String(saving));
      panel.dataset.loading = String(!loaded && !readError);
      retry.hidden = !readError;
      tools.hidden = !rows.length;
      if (!rows.length) search.value = '';
      clear.hidden = !search.value;
      const query = fold(search.value.trim());
      const filtered = query ? rows.filter(r=>fold(r.word).includes(query)) : rows;
      if (offset >= filtered.length) offset = Math.max(0,Math.ceil(filtered.length/pageSize)-1)*pageSize;
      const end = Math.min(offset+pageSize,filtered.length);
      pager.hidden = filtered.length <= pageSize;
      back.disabled = offset === 0;
      next.disabled = end === filtered.length;
      range.textContent = (offset+1)+'–'+end+' з '+filtered.length;
      const total = loaded ? (query ? 'Знайдено '+filtered.length+' з '+rows.length : 'Усього '+rows.length) : '';
      if (count.textContent !== total) count.textContent = total;
      notice.textContent = readError ? (loaded ? 'Список не оновлено. Показано останні доступні дані.' : 'Не вдалося завантажити слова.') :
        !loaded ? 'Завантажуємо ключові слова…' : !rows.length ? 'Список порожній. Додайте першу фразу у формі вище.' :
        !filtered.length ? 'Збігів немає. Змініть запит або очистьте пошук.' : '';
      notice.parentElement.hidden = !notice.textContent;
      // Preserve keyboard focus and text selection on unchanged background refreshes.
      const visible = filtered.slice(offset,end);
      if (wasLocked===locked && shown.length===visible.length &&
          visible.every((row,i)=>row.id===shown[i].id && row.word===shown[i].word)) return;
      shown = visible;
      wasLocked = locked;
      const items = document.createDocumentFragment();
      for (const row of visible) {
        const item = element('li','','keyword-tools');
        const name = element('span',row.word);
        const show = element('a','У стрічку','btn btn--sm btn--secondary');
        show.href = '#/';
        show.onclick = () => { selected = row.id; };
        const rename = button('Редагувати',() => edit(row));
        const remove = button('Видалити',() => {
          if (window.confirm('Видалити «'+row.word+'»?')) save(row,null);
        },'ghost');
        rename.disabled = remove.disabled = locked;
        for (const action of [show,rename,remove]) action.setAttribute('aria-label',action.textContent+' «'+row.word+'»');
        const actions = element('div','','keyword-actions');
        actions.append(show,rename,remove);
        item.append(name,actions);
        items.append(item);
      }
      list.replaceChildren(items);
    }
    page.append(styles,title,help,form,panel);
    main.replaceChildren(page);
    updatePage = () => {if (page.isConnected) render();};
    render();
  }
  return {refresh,mount,mountSelect,selectedWord};
}
