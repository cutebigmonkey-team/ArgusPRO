const TABS = [
  {href: '#/', uk: 'Пости', en: 'Posts'},
  {href: '#/dsns', uk: 'ДСНС', en: 'DSNS'},
  {href: '#/comments', uk: 'Коментарі', en: 'Comments'},
  {href: '#/maps', uk: 'Карти', en: 'Maps'},
];

function english() {
  return document.documentElement.lang === 'en';
}

function label(item) {
  return english() ? item.en : item.uk;
}

function scrollerOf(node) {
  return node?.closest?.('.dashboard-shell__wrapper') || null;
}

export function nearViewport(node) {
  const scroller = scrollerOf(node);
  const rect = node.getBoundingClientRect();
  if (!scroller) return rect.top < window.innerHeight + 160 && rect.bottom > 0;
  const bounds = scroller.getBoundingClientRect();
  return rect.top < bounds.bottom + 160 && rect.bottom > bounds.top;
}

function tuneImage(img) {
  if (!(img instanceof HTMLImageElement) || img.dataset.argusMedia) return;
  img.dataset.argusMedia = '1';
  img.decoding = 'async';
  if (!img.getAttribute('alt')) img.alt = '';
  const cards = img.closest('.post-list')?.querySelectorAll('.post-card__thumb-img');
  const index = cards ? [...cards].indexOf(img) : 99;
  if (index >= 0 && index < 2) {
    img.loading = 'eager';
    img.fetchPriority = 'high';
  } else {
    img.loading = 'lazy';
    img.fetchPriority = 'low';
  }
}

function tuneVideo(video) {
  if (!(video instanceof HTMLVideoElement) || video.dataset.argusMedia) return;
  if (!video.closest('.post-card, .cloud-comments')) return;
  video.dataset.argusMedia = '1';
  video.preload = 'none';
  video.autoplay = false;
  video.removeAttribute('autoplay');
}

function openLightbox(src, alt) {
  if (!src || document.querySelector('.argus-lightbox')) return;
  const frame = document.createElement('div');
  frame.className = 'argus-lightbox';
  frame.tabIndex = -1;
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'argus-lightbox__close';
  close.textContent = english() ? 'Close' : 'Закрити';
  const picture = document.createElement('img');
  picture.src = src;
  picture.alt = alt || '';
  picture.decoding = 'async';
  const dismiss = () => frame.remove();
  close.onclick = dismiss;
  frame.onclick = event => { if (event.target === frame) dismiss(); };
  frame.addEventListener('keydown', event => { if (event.key === 'Escape') dismiss(); });
  frame.append(close, picture);
  document.body.append(frame);
  close.focus();
}

function paintMedia(root) {
  root.querySelectorAll('img').forEach(tuneImage);
  root.querySelectorAll('video').forEach(tuneVideo);
}

let moreLock = false;
function loadNearby() {
  if (moreLock || !document.body.classList.contains('cloud-authenticated')) return;
  const buttons = document.querySelectorAll('.post-list__footer .btn, .cloud-comments > .comments-load-more');
  for (const button of buttons) {
    if (button.disabled || button.hidden || !nearViewport(button)) continue;
    moreLock = true;
    button.click();
    requestAnimationFrame(() => {
      moreLock = false;
      loadNearby();
    });
    break;
  }
}

function syncTabs(nav) {
  const hash = location.hash || '#/';
  const active = TABS.some(tab => tab.href === hash) ? hash : '';
  for (const link of nav.querySelectorAll('a')) {
    const on = link.getAttribute('href') === active;
    link.classList.toggle('is-active', on);
    if (on) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  const more = nav.querySelector('.argus-tabbar__more');
  if (more) more.setAttribute('aria-expanded', document.body.classList.contains('cloud-menu-open') ? 'true' : 'false');
}

function syncFilterButton(button) {
  const hash = location.hash || '#/';
  const available = document.body.classList.contains('cloud-authenticated') &&
    (hash === '#/' || hash === '#/dsns' || hash === '#/comments');
  document.body.classList.toggle('argus-has-filters', available);
  if (hash === '#/') {
    const dateButton = document.getElementById('feed-period');
    const period = dateButton?.dataset.period;
    button.disabled = !dateButton;
    button.setAttribute('aria-haspopup', 'dialog');
    button.removeAttribute('aria-expanded');
    button.classList.toggle('has-period', !!period);
    button.textContent = period || (english() ? 'Filter by date' : 'Фільтр за датою');
    return;
  }
  button.disabled = false;
  button.removeAttribute('aria-haspopup');
  button.classList.remove('has-period');
  const open = document.body.classList.contains('argus-filters-open');
  button.setAttribute('aria-expanded', open ? 'true' : 'false');
  button.textContent = open
    ? (english() ? 'Close' : 'Закрити')
    : (english() ? 'Filters' : 'Фільтри');
}

function bindPull(scroller) {
  if (scroller.dataset.argusPull) return;
  scroller.dataset.argusPull = '1';
  let startY = 0;
  let armed = false;
  let delta = 0;
  scroller.addEventListener('touchstart', event => {
    armed = scroller.scrollTop <= 0;
    startY = event.touches[0]?.clientY || 0;
    delta = 0;
  }, {passive: true});
  scroller.addEventListener('touchmove', event => {
    if (!armed) return;
    delta = (event.touches[0]?.clientY || 0) - startY;
  }, {passive: true});
  scroller.addEventListener('touchend', () => {
    if (armed && delta > 72 && scroller.scrollTop <= 0) document.getElementById('cloud-refresh')?.click();
    armed = false;
    delta = 0;
  }, {passive: true});
}

function watchKeyboard() {
  const viewport = window.visualViewport;
  if (!viewport) return;
  const apply = () => {
    const inset = Math.max(0, window.innerHeight - viewport.height - viewport.offsetTop);
    document.documentElement.style.setProperty('--argus-keyboard', inset + 'px');
  };
  viewport.addEventListener('resize', apply);
  viewport.addEventListener('scroll', apply);
  apply();
}

function watchNetwork(status) {
  const banner = document.createElement('p');
  banner.className = 'argus-net';
  banner.hidden = navigator.onLine;
  banner.setAttribute('role', 'status');
  banner.textContent = english() ? 'No connection. The shell stays open and will sync when the network returns.' : 'Немає з’єднання. Оболонка лишається відкритою і синхронізується після відновлення мережі.';
  document.body.append(banner);
  const paint = () => { banner.hidden = navigator.onLine; };
  window.addEventListener('offline', paint);
  window.addEventListener('online', () => {
    paint();
    if (document.body.classList.contains('cloud-authenticated')) document.getElementById('cloud-refresh')?.click();
    if (status && navigator.onLine && !status.textContent) status.textContent = english() ? 'Connection restored' : 'З’єднання відновлено';
  });
}

function watchUpdates() {
  if (!('serviceWorker' in navigator)) return;
  const secure = window.isSecureContext && (location.protocol === 'https:' || location.hostname === 'localhost' || location.hostname === '127.0.0.1');
  if (!secure) return;
  navigator.serviceWorker.register('/sw.js', {scope: '/', updateViaCache: 'none'}).then(registration => {
    const offer = worker => {
      if (!worker || !navigator.serviceWorker.controller) return;
      let note = document.querySelector('.argus-update');
      if (!note) {
        note = document.createElement('div');
        note.className = 'argus-update';
        const text = document.createElement('p');
        text.textContent = english() ? 'A new ARGUS version is ready.' : 'Доступна нова версія ARGUS.';
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = english() ? 'Update' : 'Оновити';
        button.onclick = () => {
          registration.waiting?.postMessage('skip-waiting');
          note.remove();
        };
        note.append(text, button);
        document.body.append(note);
      }
    };
    const watchInstalling = () => {
      const worker = registration.installing;
      worker?.addEventListener('statechange', () => {
        if (worker.state === 'installed') offer(worker);
      });
    };
    registration.addEventListener('updatefound', watchInstalling);
    watchInstalling();
    if (registration.waiting) offer(registration.waiting);
    const interval = 5 * 60 * 1000;
    let lastCheck = Date.now();
    const check = () => {
      if (document.hidden || !navigator.onLine || Date.now() - lastCheck < interval) return;
      lastCheck = Date.now();
      registration.update().catch(() => {});
    };
    document.addEventListener('visibilitychange', check);
    window.setInterval(check, interval);
    let reloading = false;
    navigator.serviceWorker.addEventListener('controllerchange', () => {
      if (reloading) return;
      reloading = true;
      location.reload();
    });
  }).catch(() => {});
}

export function startRuntimePerf() {
  const nav = document.createElement('nav');
  nav.className = 'argus-tabbar';
  nav.setAttribute('aria-label', english() ? 'Primary sections' : 'Основні розділи');
  for (const tab of TABS) {
    const link = document.createElement('a');
    link.href = tab.href;
    link.dataset.uk = tab.uk;
    link.dataset.en = tab.en;
    link.textContent = label(tab);
    nav.append(link);
  }
  const more = document.createElement('button');
  more.type = 'button';
  more.className = 'argus-tabbar__more';
  more.dataset.uk = 'Меню';
  more.dataset.en = 'Menu';
  more.textContent = label({uk: 'Меню', en: 'Menu'});
  more.onclick = () => document.getElementById('cloud-menu')?.click();
  nav.append(more);
  document.body.append(nav);

  const scrim = document.createElement('button');
  scrim.type = 'button';
  scrim.className = 'argus-scrim';
  scrim.setAttribute('aria-label', english() ? 'Close panel' : 'Закрити панель');
  scrim.onclick = () => {
    document.body.classList.remove('cloud-menu-open', 'argus-filters-open');
    document.getElementById('cloud-menu')?.setAttribute('aria-expanded', 'false');
    syncTabs(nav);
    syncFilterButton(filters);
  };
  document.body.append(scrim);

  const filters = document.createElement('button');
  filters.type = 'button';
  filters.className = 'argus-filter-fab';
  filters.onclick = () => {
    if ((location.hash || '#/') === '#/') {
      filters.focus();
      document.getElementById('feed-period')?.click();
      return;
    }
    document.body.classList.toggle('argus-filters-open');
    syncFilterButton(filters);
  };
  document.body.append(filters);

  const lightboxClick = event => {
    const img = event.target.closest?.('.post-card__thumb-img');
    if (event.defaultPrevented || !img || !img.src || img.closest('.post-readable')) return;
    event.preventDefault();
    openLightbox(img.currentSrc || img.src, img.alt);
  };
  document.addEventListener('click', lightboxClick);

  const root = document.getElementById('app-root');
  const refreshChrome = () => {
    for (const link of nav.querySelectorAll('a, button')) {
      const uk = link.dataset.uk;
      const en = link.dataset.en;
      if (uk && en) link.textContent = english() ? en : uk;
    }
    syncTabs(nav);
    syncFilterButton(filters);
    if (!document.body.classList.contains('cloud-authenticated')) document.body.classList.remove('argus-filters-open');
    paintMedia(root || document);
    loadNearby();
    document.querySelectorAll('.dashboard-shell__wrapper').forEach(bindPull);
  };
  const observer = new MutationObserver(() => refreshChrome());
  if (root) observer.observe(root, {childList: true, subtree: true});
  let scrollTick = false;
  document.addEventListener('scroll', () => {
    if (scrollTick) return;
    scrollTick = true;
    requestAnimationFrame(() => { scrollTick = false; loadNearby(); });
  }, true);
  const closeFeedPeriod = () => document.querySelector('.feed-period-dialog[open]')
    ?.dispatchEvent(new Event('cancel', {cancelable: true}));
  window.matchMedia('(max-width: 800px)').addEventListener('change', closeFeedPeriod);
  window.addEventListener('hashchange', () => {
    closeFeedPeriod();
    document.body.classList.remove('argus-filters-open');
    refreshChrome();
  });
  document.addEventListener('click', event => {
    if (event.target.closest?.('.sidebar a')) {
      document.body.classList.remove('cloud-menu-open', 'argus-filters-open');
      refreshChrome();
    }
  });
  watchKeyboard();
  watchNetwork(document.getElementById('cloud-status'));
  watchUpdates();
  refreshChrome();
}
