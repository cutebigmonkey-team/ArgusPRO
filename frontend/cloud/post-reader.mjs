import {originalPostUrl, toPost} from './workspace-data.mjs';
import {captureLabel,platformLabel} from './catalog.mjs';
import {retainText} from './journal.mjs';

const counters = [
  ['likes','likesKnown','Реакції','Reactions'],
  ['commentsCount','commentsKnown','Коментарі','Comments'],
  ['shares','sharesKnown','Поширення','Shares'],
  ['views','viewsKnown','Перегляди','Views']
];

function matches(preview, row) {
  return Boolean(preview.id && row && !row.sample && row.id === preview.id && row.platform === preview.platform);
}

// Only the reader consumes the optional body in a verified feed payload.
// The card, its search text and the archive checkpoint remain unchanged.
function completeBody(row) {
  if (!row || captureLabel(row) || row.capture_mode==='public_article_excerpt') return '';
  if (row.text_may_be_truncated!==true) return row.text?.trim() ? row.text : '';
  const full = row.full_text;
  return typeof full==='string' && row.text && full.length>row.text.length &&
    full.startsWith(row.text) && full.trim() ? full : '';
}

// A lagging projection can supply the missing body, never undo a newer
// edit or replace the newest metrics. Keep identity stable across syncs.
const expandedRows = new WeakMap();
function supplement(latest, candidate) {
  if (!latest || !candidate || candidate===latest) return latest ?? candidate;
  const cached = expandedRows.get(latest);
  if (cached?.candidate===candidate) return cached.result;
  const body = completeBody(candidate);
  if (!body) return latest;
  const source = candidate.text_may_be_truncated===true
    ? {...candidate,text:body,text_may_be_truncated:false} : candidate;
  const merged = retainText(latest,source);
  if (merged===latest) return latest;
  const result = {...merged, url:latest.url || candidate.url,
    files:latest.files?.length ? latest.files : candidate.files};
  expandedRows.set(latest,{candidate,result});
  return result;
}

// Each index is bounded. Keep searching after a matching teaser.
export function readerJournalRow(preview, {lookup, tail, recent, platforms, feed, hot, lanes}) {
  const same = row=>matches(preview,row);
  const live = lookup?.(preview.id);
  let fallback = same(live) ? live : undefined;
  if (completeBody(fallback)) return fallback;
  fallback = supplement(fallback,tail?.entries.find(entry=>same(entry.row))?.row);
  if (completeBody(fallback)) return fallback;
  const platform = preview.platform;
  for (const rows of [recent, platforms?.get(platform), feed, hot?.items,
                      hot?.byPlatform?.get(platform), lanes?.peek(platform)?.items]) {
    const row = rows?.find(same);
    if (!row) continue;
    fallback = supplement(fallback,row);
    if (completeBody(fallback)) return fallback;
  }
  return fallback;
}

// A preview can supply a link and metadata but never a partial body.
export function postDetails(preview, items) {
  const row = items?.find(item => matches(preview,item));
  const body = completeBody(row);
  const archived = row ? toPost(body && row.text_may_be_truncated===true
    ? {...row, text:body, text_may_be_truncated:false} : row) : null;
  const result = {...preview, files:row?.files?.length ? row.files : preview.files || []};
  if (archived) {
    if (body && !archived.textMayBeTruncated &&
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
  result.url = originalPostUrl(preview.platform,archived?.url) || originalPostUrl(preview.platform,preview.url);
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
      v.archived = snapshot?.items?.find(item=>matches(v.preview,item));
      v.saved = postDetails(v.preview,[v.archived]);
    }
    v.failed = failed;
    v.loading = loading;
    v.rendered = true;
    v.row = row;
    // Keep a verified body through timeouts and compatible refreshes only.
    if (row) v.verified = completeBody(row) ? row : supplement(supplement(row,v.verified),v.archived);
    const chosen = v.verified;
    const p = !chosen ? v.saved : chosen.text_may_be_truncated===true && !completeBody(chosen)
      ? postDetails({...v.preview,textMayBeTruncated:true},[chosen])
      : postDetails(v.saved,[chosen]);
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
    // Never copy the placeholder, loading message or a truncated preview.
    v.copyText.hidden = !text && !title;
    v.copyLink.hidden = !p.url;
    v.actions.hidden = v.copyText.hidden && v.copyLink.hidden;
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
    const platform = element('span','post-reader__platform',platformLabel(preview.platform) || 'ARGUS');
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
    const actions = element('div','post-reader__actions');
    const actionStyle = element('style','',`
      dialog.post-reader .post-reader__actions:not([hidden]) {display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:16px}
      dialog.post-reader .post-reader__actions button {font-size:13px;color:var(--graphite-link);padding-inline:10px}
      dialog.post-reader .post-reader__feedback {color:var(--text-secondary);font-size:13px;line-height:1.5}
      @media (max-width:480px) {
        dialog.post-reader .post-reader__actions button {flex:1 1 0;min-width:0;padding-inline:6px}
        dialog.post-reader .post-reader__feedback:not(:empty) {flex-basis:100%}
        dialog.post-reader .post-reader__panel > footer {flex-wrap:wrap}
      }`);
    const feedback = element('span','post-reader__feedback');
    feedback.setAttribute('role','status');
    async function copy(kind) {
      const isText = kind === 'text';
      if (!dialog.open || (isText ? copyText.hidden : copyLink.hidden)) return;
      feedback.textContent = '';
      const value = isText ? [title.textContent,text.textContent].filter(Boolean).join('\n\n')
        : link.getAttribute('href');
      if (!value) return;
      try {
        await navigator.clipboard.writeText(value);
        feedback.textContent = isText ? t('Текст скопійовано','Text copied') : t('Посилання скопійовано','Link copied');
      } catch {
        feedback.textContent = t('Не вдалося скопіювати. Перевірте дозвіл браузера на доступ до буфера обміну.',
          'Copy failed. Check your browser’s clipboard permissions.');
      }
    }
    const copyText = button('post-reader__copy-text',t('Копіювати текст','Copy text'),()=>copy('text'));
    const copyLink = button('post-reader__copy-link',t('Копіювати посилання','Copy link'),()=>copy('link'));
    actions.append(copyText,copyLink,feedback);
    body.append(actions,title,text,note,again,media,counts);
    const footer = element('footer');
    const link = element('a','post-reader__source',t('Перейти до джерела','Open original'));
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.referrerPolicy = 'no-referrer';
    link.append(element('span','','↗'));
    link.lastChild.setAttribute('aria-hidden','true');
    footer.append(button('post-reader__back',t('Назад','Back'),close),link);
    panel.append(head,body,footer);
    dialog.append(panel,actionStyle);
    const view = {dialog, opener, preview, hash:location.hash, urls:new Set(), t, en,
                  source, date, title, text, note, again, media, counts, link, actions, copyText, copyLink};
    active = view;
    dialog.oncancel = event => {event.preventDefault(); close();};
    dialog.onclose = () => {if (active === view) close();};
    dialog.onclick = event => {if (event.target === dialog) close();};
    document.body.append(dialog);
    sync();
    dialog.showModal();
    if (view.needsHistory) demandHistory(preview.platform);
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
