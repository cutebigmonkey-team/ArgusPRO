import {LAYOUTS,REGIONS,normalizePreferences,matchesChannel,validateCatalog,mergeHealth} from './tv-core.mjs';
import {TVPlayer,isRutube,hasFrameAudio,usesNativeRutube} from './tv-player.mjs';
const el=(tag,cls='',text='')=>{const n=document.createElement(tag);n.className=cls;n.textContent=text;return n;};
const read=(key,fallback)=>{try{return JSON.parse(localStorage.getItem(key))||fallback;}catch{return fallback;}};
const store=(key,value)=>{try{localStorage.setItem(key,JSON.stringify(value));return true;}catch{return false;}};
const button=(label,action,cls='')=>{const n=el('button',cls,label);n.type='button';n.onclick=action;return n;};
const link=(text,url)=>{const n=el('a','tv-link',text);n.href=url;n.target='_blank';n.rel='noopener noreferrer';return n;};
const statusNames = {
  LIVE: 'У прямому ефірі', UNKNOWN: 'Не підтверджено', CONNECTING: 'Підключення…',
  RECONNECTING: 'Повторне підключення…', RESTRICTED: 'Обмежено', OFFLINE: 'Немає зв’язку',
  BUFFERING: 'Буферизація…', PAUSED: 'Пауза', WAITING: 'Очікування',
  EXTERNAL: 'Плеєр мовника', PLAYING: 'Відтворюється', CHOICE: 'Вибір перегляду',
};
function nativePanel(channel,source,start,back){
  const panel=el('div','tv-view-options');
  const title=el('strong','','Прямий ефір');
  const explanation=el('p');explanation.setAttribute('role','status');
  const actions=el('div','tv-view-actions');
  const launch=button('Спробувати в ARGUS',start,'tv-view-launch');
  const cancel=button('Скасувати',back);
  actions.append(launch,cancel,link('Ефір на RUTUBE',source.evidenceUrl),link('Сайт мовника',channel.officialUrl));
  const content=el('div','tv-view-content');content.append(title,explanation,actions);
  // The outer document can load even while its nested media frame is blank.
  // Keep recovery actions above the screen, outside the broadcaster's frame.
  const recovery=el('div','tv-controls');
  recovery.append(el('small','tv-view-hint','Немає відео?'),button('Варіанти перегляду',back));
  if(channel.newsUrl==='https://rutube.ru/feeds/rentv/news/'){
    const archive=el('div','tv-view-archive');
    archive.append(link('Записи новин РЕН ТВ',channel.newsUrl));content.append(archive);
    recovery.append(link('Записи новин РЕН ТВ',channel.newsUrl));
  }
  panel.append(content);
  return {panel,recovery,update(status,reason){
    const waiting=status==='CONNECTING';
    panel.hidden=status==='EXTERNAL';
    recovery.hidden=!panel.hidden;
    title.textContent=waiting?'Завантажуємо плеєр…':status==='OFFLINE'?'Ефір не завантажився':'Прямий ефір';
    explanation.textContent=waiting?'Чекаємо на відповідь мовника до 15 секунд.':reason;
    cancel.hidden=!waiting;launch.hidden=waiting;
    launch.textContent=status==='OFFLINE'?'Повторити в ARGUS':'Спробувати в ARGUS';
  }};
}
const frameInfo=source=>hasFrameAudio(source)?' · Якість у плеєрі RUTUBE':' · Звук і якість у плеєрі мовника';
const watchOnRutube=channel=>/^https:\/\/rutube\.ru\/live\/video\/[a-f0-9]{32}\/$/.test(channel.watchUrl);
const formatKyiv = new Intl.DateTimeFormat('uk-UA', {dateStyle: 'short', timeStyle: 'medium', timeZone: 'Europe/Kyiv'});
const kyivTime = value => {
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? formatKyiv.format(date) + ' (Київ)' : 'час невідомий';
};
export function createTelevision(drive,{Player=TVPlayer,storageKey='argus-tv-v1'}={}) {
  const key=storageKey,goodKey=storageKey==='argus-tv-v1'?'argus-tv-last-good-v1':storageKey+'-last-good';
  let main,channels=[],prefs,epoch=0,activeSlot=0,audioSlot=-1,region='Усі країни',query='',wall,list,count,note,regionNav,layoutButtons,presetSelect;
  let refreshTimer,observer,cloudBusy=false;const players=new Map(),tiles=new Map(),states=new Map();
  const rows = new Map();
  let search, toggleCatalog, resultCount, reset, empty;
  const lastGood=read(goodKey,{});
  const alive=()=>main?.isConnected;
  function save(){
    const saved = store(key, prefs);
    if (!saved && note) note.textContent = 'Браузер не дозволяє зберегти налаштування.';
    return saved;
  }
  function syncAudio(){for(const [slot,player] of players)player.setAudio(slot!==audioSlot,prefs.volume);
    for(const [slot,tile] of tiles){const b=tile.querySelector('[data-audio]');if(b){b.textContent=slot===audioSlot?'Вимкнути звук':'Увімкнути звук';b.setAttribute('aria-pressed',String(slot===audioSlot));}}}
  function selectSlot(slot) {
    activeSlot = slot;
    for (const [i, tile] of tiles) {
      tile.classList.toggle('is-selected', i === slot);
      tile.querySelector('[data-select]').setAttribute('aria-pressed', String(i === slot));
    }
    if (note) {
      const channel = channels.find(c => c.id === prefs.slots[slot]);
      note.textContent = channel
        ? `Вибрано комірку ${slot + 1} · ${channel.name}`
        : `Комірка ${slot + 1} · Виберіть канал у каталозі.`;
    }
    for (const [id, {choose}] of rows) choose.setAttribute('aria-pressed', String(prefs.slots[slot] === id));
  }
  function chooseSlot(slot) {
    selectSlot(slot);
    if (toggleCatalog.offsetWidth) toggleCatalog.setAttribute('aria-expanded', 'true');
    search.focus();
  }
  function setChannel(id) {
    if (prefs.slots[activeSlot] !== id) {
      prefs.slots[activeSlot] = id;
      renderSlot(activeSlot);
      selectSlot(activeSlot);
      syncAudio();
      save();
    }
    if (toggleCatalog.offsetWidth) {
      toggleCatalog.setAttribute('aria-expanded', 'false');
      tiles.get(activeSlot).querySelector('[data-select]').focus();
    }
  }
  function swapSlots(from, to) {
    [prefs.slots[from], prefs.slots[to]] = [prefs.slots[to], prefs.slots[from]];
    audioSlot = -1;
    renderSlot(from);
    renderSlot(to);
    selectSlot(to);
    syncAudio();
    save();
    tiles.get(to).querySelector('[data-select]').focus();
  }
  function favorite(id){prefs.favorites=prefs.favorites.includes(id)?prefs.favorites.filter(x=>x!==id):[...prefs.favorites,id];save();renderCatalog();
    for(const [slot,tile] of tiles){if(prefs.slots[slot]===id){const b=tile.querySelector('[data-favorite]');b.textContent=prefs.favorites.includes(id)?'★':'☆';b.setAttribute('aria-pressed',String(prefs.favorites.includes(id)));}}}
  function updateCounts(){if(!count)return;const live=[...states.values()].filter(s=>s.status==='LIVE').length;
    const playing=[...states.values()].filter(s=>s.status==='PLAYING').length;
    const activity=playing?'Відтворюється:\u00a0'+(live+playing):'В ефірі:\u00a0'+live;
    count.textContent=`Каналів:\u00a0${channels.length} · Вбудовано:\u00a0${channels.filter(c=>c.sources.length).length} · ${activity}`;}
  function state(slot,value){states.set(slot,value);const tile=tiles.get(slot);if(!tile)return;
    const badge=tile.querySelector('.tv-status');badge.textContent=statusNames[value.status] || statusNames.UNKNOWN;badge.dataset.status=value.status;
    const sourceSelect=tile.querySelector('.tv-source');if(sourceSelect&&value.sourceId)sourceSelect.value=value.sourceId;
    const channel=channels.find(c=>c.id===prefs.slots[slot]),source=channel?.sources.find(s=>s.id===value.sourceId);
    if(source){const audio=tile.querySelector('[data-audio]');if(audio)audio.hidden=source.type==='iframe'&&!hasFrameAudio(source);
      const low=tile.querySelector('[data-low-quality]');
      if(low)low.hidden=!hasFrameAudio(source)||['RESTRICTED','OFFLINE'].includes(value.status);
      const q=tile.querySelector('.tv-quality');if(q)q.hidden=['youtube','iframe'].includes(source.type);
      const meta=tile.querySelector('.tv-meta');if(meta)meta.textContent=`${channel.country} · ${channel.language}`+(source.type==='iframe'?frameInfo(source):source.type==='youtube'?' · Якість у плеєрі YouTube':'');}
    const reason = String(value.reason || '');
    const connection=tile.querySelector('.tv-connection');
    connection.textContent = /https?:\/\/|bearer\s|token=|signature=/i.test(reason)
      ? 'Перевірте підключення або відкрийте офіційний ефір.' : reason;
    if(tile.viewOptions){
      tile.viewOptions.update(value.status,connection.textContent);
      connection.hidden=true;
      if(value.status==='EXTERNAL')badge.textContent='Ефір не підтверджено';
    }
    tile.querySelector('.tv-last-success').textContent=value.lastSuccess?'Останнє підключення: '+kyivTime(value.lastSuccess):source?.type==='iframe'||!channel?.sources.length?'':'У цій сесії ще не підключено';
    const quality=tile.querySelector('.tv-quality');const options=players.get(slot)?.qualities()||[];
    if (quality) {
      if (quality.dataset.source !== value.sourceId || value.status === 'CONNECTING') {
        quality.options.length = 1;
        quality.dataset.source = value.sourceId || '';
      }
      if (options.length && quality.options.length === 1) for (const o of options) quality.add(new Option(o.label, o.value));
      quality.disabled = quality.options.length < 2;
    }
    updateCounts();}
  function startPlayer(slot,host,channel){const p=new Player({host,channel,preferredSource:lastGood[channel.id]?.sourceId,volume:prefs.volume,
    lastSuccess:lastGood[channel.id]?.at,
    onAudioIntent:()=>{audioSlot=slot;syncAudio();},
    onState:value=>state(slot,value),onSuccess:sourceId=>{lastGood[channel.id]={sourceId,at:new Date().toISOString()};store(goodKey,lastGood);}});
    players.set(slot,p);}
  function renderSlot(slot){
    players.get(slot)?.destroy();players.delete(slot);states.delete(slot);
    const old=tiles.get(slot);if(old)observer?.unobserve(old);
    const tile=el('article','tv-tile');tile.dataset.slot=String(slot);tiles.set(slot,tile);
    if(old)old.replaceWith(tile);else wall.append(tile);
    const header=el('header','tv-tile-header');
    const select=button(String(slot+1).padStart(2,'0'),()=>chooseSlot(slot),'tv-slot-number');select.dataset.select='';select.setAttribute('aria-label',`Вибрати комірку ${slot+1}`);header.append(select);
    const channel=channels.find(c=>c.id===prefs.slots[slot]);
    const title = channel?.name || 'Додати канал';
    tile.setAttribute('aria-label', `Комірка ${slot+1} · ${title}`);
    header.append(el('strong','',title));
    const badge=el('span','tv-status',channel ? statusNames.UNKNOWN : '');header.append(badge);tile.append(header);
    const host=el('div','tv-screen');tile.append(host);
    // Drag only the header: native player controls remain usable.
    header.draggable=true;header.ondragstart=e=>{e.dataTransfer.setData('text/argus-tv-slot',String(slot));};
    tile.ondragover=e=>e.preventDefault();tile.ondrop=e=>{e.preventDefault();const raw=e.dataTransfer.getData('text/argus-tv-slot');if(!/^\d+$/.test(raw))return;
      const from=Number(raw);if(from>=prefs.layout||from===slot)return;
      swapSlots(from,slot);};
    const controls=el('div','tv-controls');tile.append(controls);
    if(!channel){host.append(button('+ Вибрати канал',()=>chooseSlot(slot),'tv-add'));observer?.observe(tile);return;}
    const meta=el('p','tv-meta',`${channel.country} · ${channel.language}`);tile.append(meta);
    const audio=button('Увімкнути звук',()=>{audioSlot=audioSlot===slot?-1:slot;syncAudio();});audio.dataset.audio='';
    const refresh=button('Оновити',()=>players.get(slot)?.retry());
    const full = button('⛶', async () => {
      try {
        if (document.fullscreenElement === tile) await document.exitFullscreen();
        else await tile.requestFullscreen();
      } catch {
        note.textContent = 'Повноекранний режим недоступний у цьому браузері.';
      }
    });
    const labelFullscreen = () => {
      full.title = document.fullscreenElement === tile ? 'Вийти з повного екрана' : 'На весь екран';
      full.setAttribute('aria-label', full.title);
    };
    tile.onfullscreenchange = labelFullscreen;
    labelFullscreen();
    const star=button(prefs.favorites.includes(channel.id)?'★':'☆',()=>favorite(channel.id));star.dataset.favorite='';star.setAttribute('aria-label','В обране');star.setAttribute('aria-pressed',String(prefs.favorites.includes(channel.id)));
    controls.append(audio,refresh,full,star);
    if(channel.sources.some(hasFrameAudio)){
      const low=button('Спробувати 360p',()=>players.get(slot)?.retryLowQuality());
      low.dataset.lowQuality='';low.title='Перезапустити відео зі зниженою початковою якістю';
      controls.append(low);
    }
    const quality=el('select','tv-quality');quality.setAttribute('aria-label','Якість відео');quality.add(new Option('Якість: авто','-1'));quality.onchange=()=>players.get(slot)?.quality(quality.value);controls.append(quality);
    if(channel.sources.length && channel.sources.every(s=>s.type==='youtube')){quality.hidden=true;meta.append(' · Якість у плеєрі YouTube');}
    if(channel.sources[0]?.type==='iframe'){audio.hidden=!hasFrameAudio(channel.sources[0]);quality.hidden=true;meta.append(frameInfo(channel.sources[0]));}
    if(channel.sources.length>1){const sourceSelect=el('select','tv-source');sourceSelect.setAttribute('aria-label','Джерело трансляції');
      for(const s of channel.sources)sourceSelect.add(new Option(s.type==='iframe'?'Плеєр мовника':s.candidateVideoId?'Прямий ефір YouTube':s.type==='youtube'?'Актуальний ефір каналу':'Офіційний '+s.type.toUpperCase(),s.id));
      sourceSelect.onchange=()=>{players.get(slot)?.selectSource(sourceSelect.value);};controls.append(sourceSelect);}
    const move=el('select','tv-move');move.setAttribute('aria-label','Перемістити канал до комірки');move.add(new Option('Перемістити…',''));
    for(let i=0;i<prefs.layout;i++)if(i!==slot)move.add(new Option('Комірка '+(i+1),String(i)));
    move.onchange=()=>{if(move.value==='')return;swapSlots(slot,Number(move.value));};
    if(prefs.layout>1)controls.append(move);
    const connection=el('p','tv-connection'),last=el('p','tv-last-success');
    tile.append(connection,last);
    if(channel.sources.length===1&&usesNativeRutube(channel.sources[0])){
      const mount=el('div');
      const back=()=>players.get(slot)?.retry();
      const options=nativePanel(channel,channel.sources[0],()=>players.get(slot)?.launchNative(),back);
      tile.viewOptions=options;
      refresh.remove();
      host.before(options.recovery);
      host.append(mount,options.panel);
      startPlayer(slot,mount,channel);observer?.observe(tile);return;
    }
    const original = link('Офіційний ефір', channel.officialUrl);
    original.setAttribute('aria-label', 'Офіційний ефір у новій вкладці · ' + channel.name);
    tile.append(original);
    for(const s of channel.sources){
      const provider=isRutube(s)?'RUTUBE':s.type==='iframe'&&s.url.startsWith('https://rumble.com/embed/')?'Rumble':null;
      if(provider)tile.append(link('Відкрити на '+provider,s.evidenceUrl));
      if(hasFrameAudio(s))controls.append(link('Плеєр в окремій вкладці',s.url));
      else if(isRutube(s))controls.append(original);
    }
    startPlayer(slot,host,channel);
    if(!channel.sources.length){
      const empty=el('div','tv-empty',channel.status==='RESTRICTED'?'Вбудовування обмежено':'Вбудований ефір ще не підтверджено');
      if(watchOnRutube(channel)){
        empty.textContent='Відкрийте ефір у новій вкладці';
        empty.append(el('br'),link('Дивитися на RUTUBE',channel.watchUrl),link('Сайт мовника',channel.officialUrl));
      }
      host.append(empty);audio.disabled=true;refresh.disabled=true;quality.hidden=true;
    }
    observer?.observe(tile);
  }
  function renderWall(){for(const p of players.values())p.destroy();players.clear();tiles.clear();states.clear();observer?.disconnect();wall.replaceChildren();wall.dataset.layout=String(prefs.layout);
    audioSlot=-1;activeSlot=Math.min(activeSlot,prefs.layout-1);
    for(let slot=0;slot<prefs.layout;slot++)renderSlot(slot);
    selectSlot(activeSlot);
    syncAudio();
    for(const b of layoutButtons.children)b.setAttribute('aria-pressed',String(Number(b.dataset.layout)===prefs.layout));updateCounts();}
  function buildCatalog() {
    // Keep row identity and keyboard focus stable across searches and favorite changes.
    const items = document.createDocumentFragment();
    for (const c of channels) {
      const row = el('div', 'tv-channel');
      const choose = button('', () => setChannel(c.id), 'tv-channel-select');
      const logo = el('span', 'tv-monogram', c.name.replace(/[^\p{L}\p{N}]/gu, '').slice(0, 2).toUpperCase());
      logo.setAttribute('aria-hidden', 'true');
      const text = el('span');
      text.append(el('strong', '', c.name), el('small', '', `${c.country} · ${c.language}`));
      if (!c.sources.length) text.append(el('small', 'tv-catalog-state', watchOnRutube(c) ? 'У новій вкладці' : c.status === 'RESTRICTED' ? 'Обмежено' : 'Не перевірено'));
      choose.append(logo, text);
      const star = button('', () => favorite(c.id), 'tv-favorite');
      star.setAttribute('aria-label', 'Обране: ' + c.name);
      row.append(choose, star);
      items.append(row);
      rows.set(c.id, {row, choose, star});
    }
    empty = el('p', 'tv-empty', 'Немає каналів за цими умовами. Скиньте фільтри або змініть запит.');
    list.append(items, empty);
  }
  function renderCatalog() {
    let found = 0;
    for (const channel of channels) {
      const {row, star} = rows.get(channel.id);
      const visible = matchesChannel(channel, query.trim(), region, prefs.favorites);
      if (!visible && row.contains(document.activeElement)) search.focus();
      if (row.hidden === visible) row.hidden = !visible;
      if (visible) found++;
      const favorite = prefs.favorites.includes(channel.id);
      if (star.getAttribute('aria-pressed') !== String(favorite)) {
        star.setAttribute('aria-pressed', String(favorite));
        star.textContent = favorite ? '★' : '☆';
        star.title = favorite ? 'Вилучити з обраного' : 'Додати до обраного';
      }
    }
    empty.hidden = found > 0;
    resultCount.textContent = `Знайдено ${found} із ${channels.length}`;
    reset.disabled = !query && region === REGIONS[0];
    for (const b of regionNav.children) b.setAttribute('aria-pressed', String(b.textContent === region));
  }
  function navigateCatalog(event) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing) return;
    if (event.key === 'Escape' && toggleCatalog.offsetWidth && toggleCatalog.getAttribute('aria-expanded') === 'true') {
      // Preserve native Escape-to-clear in the search field.
      if (event.target === search && search.value) return;
      event.preventDefault();
      toggleCatalog.setAttribute('aria-expanded', 'false');
      toggleCatalog.focus();
      return;
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    if (event.target !== search && !event.target.matches('.tv-channel-select')) return;
    const visible = [...list.querySelectorAll('.tv-channel:not([hidden]) .tv-channel-select')];
    const index = visible.indexOf(event.target);
    const next = event.key === 'ArrowDown' ? visible[index + 1] : index === 0 ? search : visible[index - 1];
    if (!next) return;
    event.preventDefault();
    next.focus();
  }
  function presets(){presetSelect.replaceChildren(new Option('Збережені стіни…',''));prefs.presets.forEach((p,i)=>presetSelect.add(new Option(p.name,String(i))));}
  async function refreshHealth(){const current=epoch;if(!drive?.readTvHealth)return;
    try {const snapshot=await drive.readTvHealth();if(current!==epoch||!alive())return;channels=mergeHealth(channels,snapshot);
      // Update source metadata in place. Running players are not restarted by archive refreshes.
      for(const [slot,p] of players){const c=channels.find(c=>c.id===prefs.slots[slot]);if(c)p.sources=p.sources.map(s=>c.sources.find(n=>n.id===s.id)||s);}
      if(snapshot)note.textContent='Хмарна перевірка: '+kyivTime(snapshot.checkedAt);
    } catch {if(current===epoch&&note)note.textContent='Хмарна перевірка недоступна. Статус визначає плеєр.';}}
  function clear(){epoch++;clearInterval(refreshTimer);observer?.disconnect();observer=null;for(const p of players.values())p.destroy();players.clear();tiles.clear();states.clear();main=null;audioSlot=-1;
    rows.clear();
    search = toggleCatalog = resultCount = reset = empty = wall = list = count = note = regionNav = layoutButtons = presetSelect = null;
    query = '';
    region = REGIONS[0];
  }
  return {clear,refresh:refreshHealth,
    async mount(target){clear();main=target;const current=epoch;
      const loading = el('section','argus-tv','Завантаження телеканалів…');
      loading.setAttribute('role','status');
      main.replaceChildren(loading);
      try {const response=await fetch(new URL('./tv-catalog.json',import.meta.url));if(!response.ok)throw new Error('Каталог недоступний');
        const data=await response.json();if(current!==epoch||!alive())return;channels=validateCatalog(data);prefs=normalizePreferences(read(key,{}),channels);
        const shell=el('section','argus-tv');const top=el('header','tv-top');
        const heading=el('div');heading.append(el('h1','','Телебачення'));
        count=el('p','tv-summary');heading.append(count);top.append(heading);layoutButtons=el('div','tv-layouts');layoutButtons.setAttribute('role','group');layoutButtons.setAttribute('aria-label','Розкладка каналів');
        for(const layout of LAYOUTS){const b=button(layout===1?'1 канал':`${Math.sqrt(layout)} × ${Math.sqrt(layout)}`,()=>{if(prefs.layout===layout)return;prefs.layout=layout;renderWall();save();});b.dataset.layout=layout;layoutButtons.append(b);}top.append(layoutButtons);shell.append(top);
        const toolbar=el('div','tv-toolbar');const volume=el('input');volume.type='range';volume.min='0';volume.max='100';volume.value=prefs.volume;volume.setAttribute('aria-label','Гучність активного каналу');volume.oninput=()=>{prefs.volume=Number(volume.value);syncAudio();save();};
        const volumeLabel = el('label', 'tv-volume', 'Гучність');
        volumeLabel.append(volume);
        const presetsPanel = el('details', 'tv-presets');
        presetsPanel.append(el('summary', '', 'Налаштування стіни'));
        const actions = el('div', 'tv-actions');
        presetsPanel.append(actions);
        toolbar.append(button('Вимкнути весь звук',()=>{audioSlot=-1;syncAudio();},'tv-mute'),volumeLabel,presetsPanel);
        presetSelect=el('select');presetSelect.setAttribute('aria-label','Збережені стіни');presetSelect.onchange=()=>{const p=prefs.presets[Number(presetSelect.value)];if(presetSelect.value!==''&&p){prefs=normalizePreferences({...prefs,...p},channels);save();renderWall();}};actions.append(presetSelect);
        const presetName=el('input');presetName.placeholder='Назва конфігурації';presetName.maxLength=60;presetName.setAttribute('aria-label','Назва конфігурації');actions.append(presetName,button('Зберегти стіну',()=>{
          const name=presetName.value.trim();if(!name){note.textContent='Введіть назву конфігурації.';presetName.focus();return;}prefs.presets=prefs.presets.filter(p=>p.name!==name).slice(-7);prefs.presets.push({name,layout:prefs.layout,slots:[...prefs.slots]});const saved=save();presets();if(saved)note.textContent='Конфігурацію збережено в цьому браузері.';}));
        async function cloud(action){if(cloudBusy)return;cloudBusy=true;note.textContent='З’єднання з особистим Google Drive…';const revision=epoch;
          try {const value=action==='save'?await drive.saveTvPreferences(prefs):await drive.loadTvPreferences();if(revision!==epoch)return;
            if(action==='load'&&value){prefs=normalizePreferences(value,channels);save();presets();renderWall();renderCatalog();volume.value=prefs.volume;}
            note.textContent=value?(action==='save'?'Налаштування збережено в особистому Google Drive.':'Налаштування відновлено з особистого Google Drive.'):'У Google Drive ще немає налаштувань телебачення.';
          }catch{if(revision===epoch)note.textContent='Не вдалося синхронізувати налаштування. Перевірте доступ до Google Drive та повторіть спробу.';}finally{cloudBusy=false;}}
        if(drive?.saveTvPreferences)actions.append(button('У хмару',()=>void cloud('save')),button('Із хмари',()=>void cloud('load')));
        shell.append(toolbar);note=el('p','tv-note','Звук вимкнено. Виберіть комірку, потім канал.');note.setAttribute('role','status');shell.append(note);
        const body=el('div','tv-body'),aside=el('aside','tv-sidebar');toggleCatalog = button('Каталог каналів', () => {
          const open = toggleCatalog.getAttribute('aria-expanded') !== 'true';
          toggleCatalog.setAttribute('aria-expanded', String(open));
          if (open) search.focus();
        }, 'tv-catalog-toggle');
        toggleCatalog.setAttribute('aria-controls', 'argus-tv-catalog');
        toggleCatalog.setAttribute('aria-expanded', 'false');
        aside.id = 'argus-tv-catalog';
        aside.setAttribute('aria-label', 'Каталог телеканалів');
        aside.onkeydown = navigateCatalog;
        search=el('input','tv-search');search.type='search';search.placeholder='Канал, країна, мова';search.setAttribute('aria-label','Пошук телеканалів');search.oninput=()=>{query=search.value;renderCatalog();};aside.append(search);
        regionNav=el('nav','tv-regions');regionNav.setAttribute('aria-label','Регіони телебачення');for(const name of REGIONS)regionNav.append(button(name,()=>{region=name;renderCatalog();}));aside.append(regionNav);
        const filterBar = el('div', 'tv-filter-bar');
        resultCount = el('span', 'tv-result-count');
        resultCount.setAttribute('role', 'status');
        reset = button('Скинути', () => {
          region = REGIONS[0];
          search.value = query = '';
          renderCatalog();
          search.focus();
        }, 'tv-reset');
        filterBar.append(resultCount, reset);
        list=el('div','tv-catalog');aside.append(filterBar, list);wall=el('div','tv-wall');
        body.append(toggleCatalog,aside,wall);shell.append(body);
        main.replaceChildren(shell);presets();buildCatalog();renderCatalog();renderWall();
        // Resource conservation without repeatedly recreating off-screen players: pause only muted videos;
        // preserve YouTube native state and never reclaim the active audio tile.
        observer=new IntersectionObserver(entries=>{for(const entry of entries){const slot=Number(entry.target.dataset.slot),p=players.get(slot);if(!p||slot===audioSlot||entry.target!==tiles.get(slot))continue;
          if(!entry.isIntersecting&&p.media&&!p.media.paused){p.media.pause();entry.target.dataset.autoPaused='media';}
          else if(!entry.isIntersecting&&p.youtube?.getPlayerState?.()===1){p.youtube.pauseVideo();entry.target.dataset.autoPaused='youtube';}
          else if(entry.isIntersecting&&entry.target.dataset.autoPaused){const kind=entry.target.dataset.autoPaused;delete entry.target.dataset.autoPaused;if(kind==='youtube')p.youtube?.playVideo();else p.media?.play().catch(()=>{});}
          if(p.hls)p.hls.autoLevelCapping=entry.isIntersecting?-1:0;
        }},{rootMargin:'160px'});for(const tile of tiles.values())observer.observe(tile);
        void refreshHealth();refreshTimer=setInterval(()=>void refreshHealth(),300000);
      } catch {
        if (current !== epoch || !alive()) return;
        clear();
        const error = el('section', 'argus-tv');
        const message = el('p', 'tv-note', 'Не вдалося відкрити телебачення. Перевірте підключення та спробуйте ще раз.');
        message.setAttribute('role', 'alert');
        error.append(message, button('Повторити спробу', () => void this.mount(target), 'tv-retry'));
        target.replaceChildren(error);
      }
    }
  };
}
