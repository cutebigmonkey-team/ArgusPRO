const SECTION_STYLES = [
  {hash: '#/tv', file: 'television.css'},
  {hash: '#/argus-ai', file: 'rag-chat.css'},
  {hash: '#/settings', file: 'control-center.css'},
  {hash: '#/personalization', file: 'control-center.css'},
  {hash: '#/profile', file: 'control-center.css'},
  {hash: '#/help', file: 'control-center.css'},
  {hash: '#/notifications', file: 'control-center.css'},
];

const TABS = [
  {hash: '#/', label: 'Пости', icon: 'feed', match: hash => hash === '#/' || hash === '' || hash === '#/feed'},
  {hash: '#/dsns', label: 'ДСНС', icon: 'dsns', match: hash => hash === '#/dsns'},
  {hash: '#/comments', label: 'Коментарі', icon: 'comments', match: hash => hash === '#/comments'},
  {hash: '#/analytics', label: 'Аналітика', icon: 'analytics', match: hash => hash === '#/analytics'},
];

export function stylesForHash(hash) {
  return [...new Set(SECTION_STYLES.filter(item => item.hash === hash).map(item => item.file))];
}

const loaded = new Set();
export function ensureSectionStyles(hash) {
  if (typeof document === 'undefined') return;
  for (const file of stylesForHash(hash)) {
    if (loaded.has(file)) continue;
    loaded.add(file);
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = new URL('./' + file, import.meta.url).href;
    document.head.append(link);
  }
}

function icon(name) {
  const paths = {
    feed: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    dsns: '<path d="M12 3 5 6v6c0 4.2 2.9 7.4 7 9 4.1-1.6 7-4.8 7-9V6l-7-3Z"/>',
    comments: '<path d="M21 12a8 8 0 0 1-8 8H7l-4 3V12a8 8 0 1 1 18 0Z"/>',
    analytics: '<path d="M4 19V5M4 19h16"/><path d="m7 15 4-4 3 3 5-6"/>',
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  };
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = paths[name] || paths.menu;
  return svg;
}

function tabbar(onMenu) {
  const nav = document.createElement('nav');
  nav.className = 'mobile-tabbar';
  nav.setAttribute('aria-label', 'Основні розділи');
  for (const tab of TABS) {
    const link = document.createElement('a');
    link.href = tab.hash;
    link.dataset.hash = tab.hash;
    link.append(icon(tab.icon), document.createElement('span'));
    link.lastChild.textContent = tab.label;
    link.addEventListener('click', () => document.body.classList.remove('cloud-menu-open'));
    nav.append(link);
  }
  const more = document.createElement('button');
  more.type = 'button';
  more.append(icon('menu'), document.createElement('span'));
  more.lastChild.textContent = 'Меню';
  more.setAttribute('aria-label', 'Інші розділи');
  more.onclick = onMenu;
  nav.append(more);
  return nav;
}

function syncTabs() {
  const hash = location.hash || '#/';
  document.body.classList.toggle('argus-map-active', hash === '#/maps');
  ensureSectionStyles(hash);
  for (const link of document.querySelectorAll('.mobile-tabbar a')) {
    const tab = TABS.find(item => item.hash === link.dataset.hash);
    const active = tab?.match(hash) || false;
    link.classList.toggle('is-active', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
}

function enhanceMedia(root) {
  for (const img of root.querySelectorAll?.('img:not([data-argus-media])') || []) {
    img.dataset.argusMedia = '1';
    if (!img.hasAttribute('loading')) img.loading = 'lazy';
    if (!img.hasAttribute('decoding')) img.decoding = 'async';
    if (!img.hasAttribute('alt')) img.alt = '';
    img.addEventListener('error', () => {
      img.classList.add('is-unavailable');
      const wrap = img.closest('.post-card__thumb, .comment-post-card__image');
      if (wrap) wrap.classList.add('media-unavailable');
    }, {once: true});
  }
  for (const video of root.querySelectorAll?.('video:not([data-argus-media])') || []) {
    if (video.closest('.tv-player, .tv-player-video, .tv-tile')) continue;
    video.dataset.argusMedia = '1';
    video.autoplay = false;
    video.preload = 'none';
    if (!video.hasAttribute('controls')) video.controls = true;
  }
}

function openViewer(src, alt) {
  const layer = document.createElement('div');
  layer.className = 'media-viewer';
  const img = document.createElement('img');
  img.src = src;
  img.alt = alt || 'Зображення публікації';
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'media-viewer__close';
  close.textContent = 'Закрити';
  const dismiss = () => layer.remove();
  close.onclick = dismiss;
  layer.onclick = event => { if (event.target === layer) dismiss(); };
  layer.addEventListener('keydown', event => { if (event.key === 'Escape') dismiss(); });
  layer.append(img, close);
  document.body.append(layer);
  close.focus();
}

function bindPull(onRefresh) {
  let startY = 0;
  let pulling = false;
  let distance = 0;
  const indicator = document.createElement('div');
  indicator.className = 'pull-indicator';
  indicator.textContent = 'Потягніть, щоб оновити';
  document.body.append(indicator);
  const scroller = () => document.querySelector('.dashboard-shell__wrapper');
  document.addEventListener('touchstart', event => {
    const node = scroller();
    if (!node || node.scrollTop > 2 || event.touches.length !== 1) { pulling = false; return; }
    startY = event.touches[0].clientY;
    distance = 0;
    pulling = true;
  }, {passive: true});
  document.addEventListener('touchmove', event => {
    if (!pulling) return;
    distance = event.touches[0].clientY - startY;
    indicator.classList.toggle('is-visible', distance > 24);
    indicator.textContent = distance > 72 ? 'Відпустіть, щоб оновити' : 'Потягніть, щоб оновити';
  }, {passive: true});
  document.addEventListener('touchend', () => {
    if (pulling && distance > 72) onRefresh();
    pulling = false;
    distance = 0;
    indicator.classList.remove('is-visible');
  });
}

function bindKeyboard() {
  const viewport = window.visualViewport;
  if (!viewport) return;
  const apply = () => {
    const inset = Math.max(0, window.innerHeight - viewport.height - viewport.offsetTop);
    document.documentElement.style.setProperty('--keyboard-inset', inset + 'px');
  };
  viewport.addEventListener('resize', apply);
  viewport.addEventListener('scroll', apply);
  apply();
}

function registerWorker() {
  if (!('serviceWorker' in navigator) || location.protocol === 'file:') return;
  navigator.serviceWorker.register('/sw.js').then(registration => {
    registration.addEventListener('updatefound', () => {
      const worker = registration.installing;
      worker?.addEventListener('statechange', () => {
        if (worker.state === 'installed' && navigator.serviceWorker.controller) showUpdate(worker);
      });
    });
  }).catch(() => {});
}

function showUpdate(worker) {
  if (document.querySelector('.app-update')) return;
  const bar = document.createElement('div');
  bar.className = 'app-update';
  bar.setAttribute('role', 'status');
  const text = document.createElement('span');
  text.textContent = 'Доступна нова версія ARGUS.';
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = 'Оновити';
  button.onclick = () => {
    worker.postMessage('skip-waiting');
    location.reload();
  };
  bar.append(text, button);
  document.body.append(bar);
}

let installed = false;
export function installShell() {
  if (installed || typeof document === 'undefined') return;
  installed = true;
  const nav = tabbar(() => document.getElementById('cloud-menu')?.click());
  document.body.append(nav);
  const filters = document.createElement('button');
  filters.type = 'button';
  filters.id = 'cloud-filters';
  filters.textContent = 'Фільтри';
  filters.setAttribute('aria-expanded', 'false');
  filters.onclick = () => {
    const open = document.body.classList.toggle('mobile-filters-open');
    filters.setAttribute('aria-expanded', String(open));
  };
  document.getElementById('cloud-toolbar')?.append(filters);
  document.addEventListener('click', event => {
    const img = event.target.closest?.('.post-card__thumb-img, .comment-post-card__image, .analytics-top-post__thumb');
    if (img?.src && !img.classList.contains('is-unavailable')) {
      event.preventDefault();
      openViewer(img.currentSrc || img.src, img.alt);
      return;
    }
    if (event.target === document.body) document.body.classList.remove('mobile-filters-open');
    const menuOpen = document.body.classList.contains('cloud-menu-open');
    if (menuOpen && !event.target.closest?.('.sidebar, #cloud-menu, .mobile-tabbar')) {
      document.body.classList.remove('cloud-menu-open');
      document.getElementById('cloud-menu')?.setAttribute('aria-expanded', 'false');
    }
  });
  window.addEventListener('hashchange', () => {
    document.body.classList.remove('mobile-filters-open');
    syncTabs();
  });
  bindPull(() => document.getElementById('cloud-refresh')?.click());
  bindKeyboard();
  const media = new MutationObserver(records => {
    for (const record of records) {
      if (record.target?.nodeType === 1) enhanceMedia(record.target);
    }
  });
  media.observe(document.body, {childList: true, subtree: true});
  enhanceMedia(document);
  window.addEventListener('offline', () => {
    document.body.classList.add('is-offline');
    const status = document.getElementById('cloud-status');
    if (status) status.textContent = 'Немає мережі. Показую збережений інтерфейс.';
  });
  window.addEventListener('online', () => {
    document.body.classList.remove('is-offline');
    document.getElementById('cloud-refresh')?.click();
  });
  registerWorker();
  syncTabs();
  window.ArgusMobile = {
    openMap() { document.body.classList.add('argus-map-active'); },
    closeMap() { document.body.classList.remove('argus-map-active'); },
    ensureSectionStyles,
  };
}

export function purgeShellCache() {
  navigator.serviceWorker?.controller?.postMessage('purge-private');
}
