import {safeUrl, toPost} from './workspace-data.mjs';

const labels = new Map(Object.entries({
  facebook:'Facebook', instagram:'Instagram', x:'X', twitter:'X', telegram:'Telegram',
  youtube:'YouTube', threads:'Threads', tiktok:'TikTok', vk:'VK', ok:'OK', max:'MAX',
  rutube:'RuTube', rss:'RSS', mailru:'Mail.ru', reddit:'Reddit', wordpress:'WordPress'
}));
const counters = [
  ['likes','likesKnown','Реакції','Reactions'],
  ['commentsCount','commentsKnown','Коментарі','Comments'],
  ['shares','sharesKnown','Поширення','Shares'],
  ['views','viewsKnown','Перегляди','Views']
];

function originalUrl(value) {
  const href = safeUrl(value);
  if (!href) return '';
  const u = new URL(href);
  return u.username || u.password ? '' : href;
}

function matches(preview, row) {
  return Boolean(preview.id && row && !row.sample && row.id === preview.id && row.platform === preview.platform);
}

// Projection rows can replace a full journal row at the same sequence.
// Consult the verified rows directly without waiting for the entire archive
// or promoting any partial replay to the workspace snapshot.
export function readerJournalRow(preview, {lookup, tail, platforms}) {
  const row = lookup?.(preview.id);
  if (matches(preview,row)) return row;
  return tail?.entries.find(entry=>matches(preview,entry.row))?.row ??
    platforms?.get(preview.platform)?.find(item=>matches(preview,item));
}

// A preview can supply a link and metadata but never a partial body.
export function postDetails(preview, items) {
  const row = items?.find(item => matches(preview,item));
  const archived = row ? toPost(row) : null;
  const result = {...preview, files:row?.files?.length ? row.files : preview.files || []};
  if (archived) {
    if (!archived.textMayBeTruncated && archived.text.trim() &&
        (preview.textMayBeTruncated || !preview.text || archived.text.length > preview.text.length)) {
      result.text = archived.text;
      result.textMayBeTruncated = false;
    }
    for (const field of ['publishedAt','discoveredAt','title']) {
      if (archived[field]) result[field] = archived[field];
    }
    if (row.source_name || row.sourceName) result.sourceName = archived.sourceName;
    for (const [key,known] of counters) {
      if (archived[known]) { result[key] = archived[key]; result[known] = true; }
    }
  }
  if (result.textMayBeTruncated) {
    result.text = '';
    result.title = '';
  }
  result.url = originalUrl(archived?.url) || originalUrl(preview.url);
  return result;
}

function element(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text) node.textContent = text;
  return node;
}
function button(cls, text, action) {
  const node = element('button', cls, text);
  node.type = 'button';
  node.onclick = action;
  return node;
}

// The feed is mounted once. WASM can replace its children or append a new page.
export function createPostReader(root, {drive, control, demandHistory, retry, state, onClose}) {
  let active;
  function close() {
    if (!active) return;
    const {dialog, opener, urls} = active;
    active = undefined;
    if (dialog.open) dialog.close();
    dialog.remove();
    for (const url of urls) drive.release(url);
    if (opener?.isConnected) opener.focus({preventScroll:true});
    onClose();
  }

  function addFiles(view, files) {
    const {media, t} = view;
    const supported = files.filter(f => /\.(png|jpe?g|mp4)$/i.test(f.name) && f.size <= 100*1024*1024);
    if (!supported.length || media.childElementCount) return;
    let images=0, videos=0;
    for (const file of supported) {
      const movie = /\.mp4$/i.test(file.name);
      const name = movie ? t('Відео','Video')+' '+(++videos) : t('Фото','Photo')+' '+(++images);
      const box = element('div','post-reader__file');
      const load = button('post-reader__load',name,async () => {
        load.disabled = true;
        load.textContent = t('Завантажую…','Loading…');
        try {
          const {type,url} = await drive.attachment(file,true);
          if (active !== view || !view.dialog.open) { drive.release(url); return; }
          if (!['image/jpeg','image/png','video/mp4'].includes(type)) {
            drive.release(url);
            throw new Error('unsupported_media');
          }
          view.urls.add(url);
          const player = element(type==='video/mp4'?'video':'img');
          if (type==='video/mp4') {
            player.controls = true;
            player.playsInline = true;
            player.setAttribute('aria-label',name);
          } else player.alt = name;
          player.onerror = () => {
            if (active !== view) return;
            drive.release(url);
            view.urls.delete(url);
            box.replaceChildren(element('p','post-reader__note',t('Не вдалося відкрити вкладення.','Could not display the attachment.')));
          };
          player.src = url;
          box.replaceChildren(player);
        } catch {
          if (active !== view) return;
          load.textContent = name+' · '+t('Повторити','Retry');
          load.disabled = false;
        }
      });
      box.append(load);
      media.append(box);
    }
  }

  function sync() {
    if (!active) return;
    const current = state();
    const {authenticated, snapshot, loading, failed} = current;
    if (!authenticated || active.hash !== location.hash) { close(); return; }
    const v = active;
    const row = readerJournalRow(v.preview,current);
    if (v.snapshot === snapshot && v.loading === loading && v.failed === failed && v.row === row && v.rendered) return;
    if (!v.rendered || v.snapshot !== snapshot) {
      v.snapshot = snapshot;
      v.saved = postDetails(v.preview,snapshot?.items);
    }
    v.failed = failed;
    v.loading = loading;
    v.rendered = true;
    v.row = row;
    // Keep the opened, verified text stable if a later page times out.
    if (row) v.verified = row;
    const p = v.verified ? postDetails(v.saved,[v.verified]) : v.saved;
    const {t} = v;
    v.source.textContent = p.sourceName || t('Невідоме джерело','Unknown source');
    v.date.textContent = [
      p.publishedAt ? control.formatDate(p.publishedAt) : t('Дата публікації невідома','Publication date unknown'),
      p.discoveredAt && t('Виявлено ','Detected ')+control.formatDate(p.discoveredAt)
    ].filter(Boolean).join(' · ');
    const text = p.text?.trim() || '';
    const title = p.title?.trim() || '';
    v.title.textContent = title && !text.startsWith(title) ? title : '';
    const missing = p.textMayBeTruncated || (!text && !title);
    const waiting = missing && loading;
    v.needsHistory = loading && (missing || !v.verified);
    const canRetry = missing && failed && !loading && Boolean(retry);
    const body = text || (title || p.textMayBeTruncated || waiting || canRetry ? '' :
      t('У цьому пості немає збереженого тексту.','No text was saved for this post.'));
    if (v.text.textContent !== body) v.text.textContent = body;
    v.text.setAttribute('aria-busy',String(Boolean(waiting)));
    v.note.textContent = waiting ? t('Завантажую повний текст…','Loading the full text…')
      : canRetry ? t('Не вдалося завантажити повний текст.','Could not load the full text.')
      : p.textMayBeTruncated ? t('Повного тексту в архіві немає.','The archive does not contain the full text.') : '';
    v.again.hidden = !canRetry;
    v.link.hidden = !p.url;
    if (p.url) v.link.href = p.url;
    else v.link.removeAttribute('href');
    v.counts.replaceChildren();
    for (const [key,known,uk,en] of counters) {
      if (p[known] === false || !Number.isSafeInteger(p[key]) || p[key]<0) continue;
      const metric = element('div');
      metric.append(element('dt','',t(uk,en)),element('dd','',p[key].toLocaleString(v.en?'en':'uk-UA')));
      v.counts.append(metric);
    }
    addFiles(v,p.files);
  }

  function open(preview, opener) {
    if (active || !preview || !state().authenticated) return;
    const en = control.preferences().language === 'en';
    const t = (uk,english) => en ? english : uk;
    const dialog = element('dialog','modal-overlay post-reader');
    const panel = element('article','post-reader__panel');
    const head = element('header');
    const author = element('div','post-reader__author');
    const platform = element('span','post-reader__platform',labels.get(preview.platform) || preview.platform || 'ARGUS');
    const source = element('h2');
    source.id = 'post-reader-source';
    dialog.setAttribute('aria-labelledby',source.id);
    const date = element('p','post-reader__date');
    const dismiss = button('post-reader__close','×',close);
    dismiss.setAttribute('aria-label',t('Закрити','Close'));
    dismiss.autofocus = true;
    author.append(platform,source,date);
    head.append(author,dismiss);
    const body = element('section','post-reader__content');
    body.tabIndex = 0;
    const title = element('h3');
    const text = element('p','post-reader__text');
    text.dir = 'auto';
    const note = element('p','post-reader__note');
    note.setAttribute('role','status');
    const again = button('post-reader__retry',t('Повторити','Retry'),()=>{retry?.();sync();});
    const media = element('div','post-reader__media');
    const counts = element('dl','post-reader__counts');
    body.append(title,text,note,again,media,counts);
    const footer = element('footer');
    const link = element('a','post-reader__source',t('Перейти до джерела','Open original'));
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.append(element('span','','↗'));
    link.lastChild.setAttribute('aria-hidden','true');
    footer.append(button('post-reader__back',t('Назад','Back'),close),link);
    panel.append(head,body,footer);
    dialog.append(panel);
    const view = {dialog, opener, preview, hash:location.hash, urls:new Set(), t, en,
                  source, date, title, text, note, again, media, counts, link};
    active = view;
    dialog.oncancel = event => {event.preventDefault(); close();};
    dialog.onclose = () => {if (active === view) close();};
    dialog.onclick = event => {if (event.target === dialog) close();};
    document.body.append(dialog);
    sync();
    dialog.showModal();
    if (view.needsHistory) demandHistory();
  }

  root.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    const explicit = event.target.closest('.post-reader-open');
    const card = event.target.closest('.post-readable');
    if (!explicit && (!card || event.target.closest('a,button,input,select,textarea,label,video,[contenteditable],[role="button"]'))) return;
    const selection = window.getSelection();
    if (!explicit && !selection?.isCollapsed && card.contains(selection?.anchorNode)) return;
    const preview = explicit?.argusPost || card?.argusPost;
    if (!preview) return;
    event.preventDefault();
    open(preview,explicit || card.querySelector('.post-reader-open'));
  });
  window.addEventListener('hashchange',close);
  return {sync,close,isOpen:()=>Boolean(active)};
}
