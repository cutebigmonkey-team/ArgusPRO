import {
  IFRAME_PERMISSIONS, IFRAME_SANDBOX, LOAD_TIMEOUT_MS, MAPS,
  isFrameAllowed, mapById,
} from './maps-catalog.mjs';
import {
  catalogGroups, mapModeLabel, openUrlFor, readPrefs, resolveTheme,
  statusLabel, writePrefs,
} from './maps-core.mjs';

const el = (tag, cls = '', text = '') => {
  const n = document.createElement(tag);
  n.className = cls;
  if (text) n.textContent = text;
  return n;
};
const button = (label, action, cls = '') => {
  const n = el('button', cls, label);
  n.type = 'button';
  n.onclick = action;
  return n;
};

// Small line symbols keep the catalog readable without loading an icon font.
const symbols = {
  dimap: 'M12 3 2 8l10 5 10-5-10-5ZM2 12l10 5 10-5M2 16l10 5 10-5',
  alerts: 'M5 14V9a7 7 0 0 1 14 0v5l2 3H3l2-3ZM10 20a2.3 2.3 0 0 0 4 0',
  'mapa-ua': 'M3 5l6-2 6 2 6-2v16l-6 2-6-2-6 2ZM9 3v16M15 5v16',
  deepstate: 'M19 10c0 5-7 12-7 12S5 15 5 10a7 7 0 0 1 14 0ZM15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
  globalmap: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM3 12h18M12 3c5 5 5 13 0 18-5-5-5-13 0-18Z',
  bezsvitla: 'M14 2 4 14h7l-1 8 10-12h-7Z',
  expand: 'M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5',
  reload: 'M20 9A8.5 8.5 0 1 0 20 15M20 4v5h-5',
};
function symbol(key) {
  const ns = 'http://www.w3.org/2000/svg';
  const icon = document.createElementNS(ns, 'svg');
  icon.setAttribute('viewBox', '0 0 24 24');
  icon.setAttribute('aria-hidden', 'true');
  icon.setAttribute('class', 'maps-symbol');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', symbols[key] || symbols['mapa-ua']);
  icon.append(path);
  return icon;
}

export function createMaps() {
  let main, prefs = readPrefs(), shell, aside, stage, note, statusEl, checkedEl, attributionEl;
  let frameHost, fallbackHost, activeFrame = null, themeObserver = null;
  let loadTimer = null, epoch = 0, checkedAt = null;
  let catalog, collapse, options, original, expand, exit, stageTools, mapTitle, navItems, mobileLayout, systemTheme, themeBar, notice;
  const tr = (uk, en) => lang() === 'en' ? en : uk;
  const alive = () => main?.isConnected;

  function lang() {
    return document.documentElement.lang === 'en' ? 'en' : 'uk';
  }
  function theme() {
    return resolveTheme(prefs.theme);
  }
  function save() {
    if (!writePrefs(prefs) && note) note.textContent = lang() === 'en'
      ? 'Browser blocked map preference storage.'
      : 'Браузер не дозволяє зберегти вибір карти.';
  }
  function entry() {
    return mapById(prefs.mapId) || MAPS[0];
  }
  function setStatus(status) {
    if (!statusEl) return;
    statusEl.dataset.status = status;
    // A popup can be blocked, and restoring the selection never opens a tab.
    statusEl.textContent = status === 'external' ? tr('Зовнішня карта', 'External map') : statusLabel(status, lang());
    if (notice) {
      notice.hidden = status !== 'loading';
      notice.textContent = statusLabel(status, lang());
    }
  }
  function setChecked(at = checkedAt) {
    if (!checkedEl) return;
    checkedEl.hidden = !at;
    if (!at) return;
    checkedEl.dateTime = at;
    const local = new Date(at).toLocaleString(tr('uk-UA', 'en-GB'), {timeZone: 'Europe/Kyiv'});
    checkedEl.textContent = tr('Остання перевірка · ', 'Last check · ') + local + tr(' (Київ)', ' (Kyiv)');
  }
  function destroyFrame() {
    if (loadTimer) { clearTimeout(loadTimer); loadTimer = null; }
    if (activeFrame) {
      activeFrame.onload = null;
      activeFrame.onerror = null;
      activeFrame.removeAttribute('src');
      activeFrame.remove();
      activeFrame = null;
    }
    if (frameHost) frameHost.replaceChildren();
  }
  function releaseInactive() {
    destroyFrame();
    if (fallbackHost) fallbackHost.hidden = true;
    if (frameHost) frameHost.hidden = true;
  }

  function showFallback(map, reason) {
    destroyFrame();
    frameHost.hidden = true;
    fallbackHost.hidden = false;
    fallbackHost.replaceChildren();
    const card = el('div', 'maps-fallback');
    card.append(el('h2', '', tr(map.nameUk, map.nameEn)));
    if (map.disclaimerUk) card.append(el('p', 'maps-disclaimer', tr(map.disclaimerUk, map.disclaimerEn)));
    const external = map.mode === 'external';
    card.append(el('p', '', reason || (external
      ? (lang() === 'en'
        ? 'This map opens on the provider’s website in a new tab.'
        : 'Карта відкривається на сайті постачальника в новій вкладці.')
      : tr(map.noteUk, map.noteEn))));
    card.append(el('p', 'maps-attr', map.attribution));
    const url = originalUrl(map);
    if (url) {
      const open = el('a', 'maps-primary', lang() === 'en' ? 'Open original resource' : 'Відкрити оригінальний ресурс');
      open.href = url;
      open.target = '_blank';
      open.rel = 'noopener noreferrer';
      const actions = el('div', 'maps-fallback-actions');
      if (!external) actions.append(button(tr('Оновити карту', 'Refresh map'), () => selectMap(map.id, {persist: false, force: true})));
      actions.append(open);
      card.append(actions);
    }
    fallbackHost.append(card);
    setStatus(external ? 'external' : 'unavailable');
  }

  function originalUrl(map) {
    // Keep a provider's original page distinct from its small embed URL.
    const url = map.url || '';
    return map.id === 'mapa-ua'
      ? url.replace(/mode=(dark|light)/, 'mode=' + theme())
      : url;
  }

  function updateOriginal(map = entry()) {
    const url = originalUrl(map);
    original.hidden = !url;
    if (url) original.href = url;
    else original.removeAttribute('href');
  }

  function mountIframe(map) {
    fallbackHost.hidden = true;
    frameHost.hidden = false;
    const url = openUrlFor(map, theme());
    if (!isFrameAllowed(url)) {
      showFallback(map, lang() === 'en'
        ? 'This domain is outside the ARGUS frame allowlist.'
        : 'ARGUS не дозволяє вбудовувати карти з цього сайту.');
      return;
    }
    destroyFrame();
    setStatus('loading');
    const frame = el('iframe', 'maps-frame');
    frame.title = tr(map.nameUk, map.nameEn);
    frame.loading = 'lazy';
    frame.referrerPolicy = 'no-referrer';
    frame.allow = IFRAME_PERMISSIONS;
    frame.setAttribute('sandbox', IFRAME_SANDBOX);
    frame.setAttribute('allowfullscreen', '');
    activeFrame = frame;
    const current = epoch;
    loadTimer = setTimeout(() => {
      if (current !== epoch || !alive() || activeFrame !== frame) return;
      setStatus('blank');
      checkedAt = new Date().toISOString();
      setChecked();
      showFallback(map, tr(
        'Карта не відповіла вчасно. Оновіть карту або відкрийте оригінал.',
        'The map did not respond in time. Refresh the map or open the original.',
      ));
    }, LOAD_TIMEOUT_MS);
    frame.onload = () => {
      if (current !== epoch || activeFrame !== frame) return;
      if (loadTimer) { clearTimeout(loadTimer); loadTimer = null; }
      checkedAt = new Date().toISOString();
      setChecked();
      setStatus('frame'); // A cross-origin load event cannot verify pixels or provider availability.
      if (note) note.textContent = lang() === 'en'
        ? 'If the map stays blank, open the original resource.'
        : 'Якщо карта не відображається, відкрийте оригінальний ресурс.';
    };
    frame.onerror = () => {
      if (current !== epoch || activeFrame !== frame) return;
      showFallback(map, tr('Не вдалося завантажити карту.', 'The embedded map could not load.'));
    };
    // Assign src after listeners so the first paint is tracked.
    frame.src = url;
    frameHost.append(frame);
    attributionEl.textContent = map.attribution;
  }

  function selectMap(id, {persist = true, force = false} = {}) {
    const map = mapById(id) || MAPS[0];
    if (!force && prefs.mapId === map.id) return;
    prefs.mapId = map.id;
    epoch++;
    checkedAt = null;
    setChecked();
    releaseInactive();
    syncNav();
    updateOriginal(map);
    attributionEl.textContent = map.attribution;
    note.textContent = tr(map.noteUk, map.noteEn);
    if (map.mode === 'external') showFallback(map);
    else mountIframe(map);
    if (persist) save();
  }

  function setCatalog(open) {
    shell.dataset.catalogOpen = String(open);
    collapse.setAttribute('aria-expanded', String(open));
    collapse.textContent = open
      ? tr('Сховати каталог', 'Hide catalog')
      : tr('Вибрати карту', 'Choose a map');
  }

  function syncNav() {
    const map = entry();
    mapTitle.textContent = tr(map.nameUk, map.nameEn);
    stageTools.querySelector('.maps-stage-name').textContent = mapTitle.textContent;
    for (const [id, item] of navItems) item.setAttribute('aria-pressed', String(id === map.id));
  }

  function renderNav() {
    catalog = el('nav', 'maps-nav');
    catalog.id = 'argus-map-catalog';
    catalog.setAttribute('aria-label', tr('Каталог карт', 'Map catalog'));
    navItems = new Map();
    // Browsing with the arrow keys must not open provider tabs.
    catalog.onkeydown = event => {
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const items = [...navItems.values()];
      const index = items.indexOf(event.target);
      if (index < 0) return;
      const destinations = {
        ArrowDown: Math.min(index + 1, items.length - 1),
        ArrowUp: Math.max(index - 1, 0),
        Home: 0, End: items.length - 1,
      };
      if (!Object.hasOwn(destinations, event.key)) return;
      event.preventDefault();
      items[destinations[event.key]].focus();
    };
    for (const group of catalogGroups()) {
      let lastMode;
      for (const map of group.items) {
        if (lastMode !== map.mode) {
          const title = map.mode === 'external' ? tr('У новій вкладці', 'In a new tab') : tr('У застосунку', 'In ARGUS');
          catalog.append(el('h2', 'maps-group', title));
          lastMode = map.mode;
        }
        const b = button('', () => {
          if (map.mode === 'external') window.open(originalUrl(map), '_blank', 'noopener,noreferrer');
          selectMap(map.id);
          if (mobileLayout.matches) {
            setCatalog(false);
            collapse.focus({preventScroll: true});
          }
        }, 'maps-item');
        const title = tr(map.nameUk, map.nameEn);
        if (map.mode === 'iframe') b.append(symbol(map.id));
        b.append(el('strong', '', title));
        b.setAttribute('aria-label', title + ' · ' + mapModeLabel(map, lang()));
        if (map.mode === 'external') {
          const icon = el('span', 'maps-open-icon');
          icon.setAttribute('aria-hidden', 'true');
          b.append(icon);
        }
        if (map.disclaimerUk) {
          const warning = el('small', 'maps-disclaimer', tr('Російське державне медіа', 'Russian state media'));
          warning.id = 'maps-warning-' + map.id;
          b.append(warning);
          b.setAttribute('aria-describedby', warning.id);
        }
        catalog.append(b);
        navItems.set(map.id, b);
      }
    }
    aside.append(catalog);
    syncNav();
  }

  function syncLayout() { setCatalog(!mobileLayout.matches && !prefs.panelCollapsed); }

  function syncFullscreen() {
    if (!stage) return;
    const full = document.fullscreenElement === stage || stage.hasAttribute('data-expanded');
    exit.hidden = !full;
    expand.setAttribute('aria-pressed', String(full));
    const focusWasInside = stage.contains(document.activeElement);
    if (full && !focusWasInside) exit.focus({preventScroll: true});
    else if (!full && (document.activeElement === exit || document.activeElement === document.body)) expand.focus({preventScroll: true});
  }

  function closeFullscreen({restoreFocus = true} = {}) {
    if (stage?.hasAttribute('data-expanded')) {
      stage.removeAttribute('role');
      stage.removeAttribute('aria-modal');
      stage.removeAttribute('aria-label');
      stage.removeAttribute('data-expanded');
    }
    document.body?.classList.remove('argus-map-expanded');
    if (stage && document.fullscreenElement === stage) void document.exitFullscreen?.().catch(() => {});
    if (restoreFocus) {
      syncFullscreen();
      if (document.fullscreenElement !== stage) expand?.focus({preventScroll: true});
    }
  }

  async function openFullscreen() {
    const target = stage;
    if (target.requestFullscreen && document.fullscreenEnabled) {
      try {
        await target.requestFullscreen();
        return;
      } catch { /* iOS and restricted browser contexts also get the inline fallback. */ }
    }
    if (target !== stage || !target.isConnected) return;
    target.setAttribute('data-expanded', '');
    target.setAttribute('role', 'dialog');
    target.setAttribute('aria-modal', 'true');
    target.setAttribute('aria-label', mapTitle.textContent);
    document.body.classList.add('argus-map-expanded');
    syncFullscreen();
  }

  function keepExpandedFocus(event) {
    if (stage?.hasAttribute('data-expanded') && !stage.contains(event.target)) exit.focus({preventScroll: true});
  }

  function onEscape(event) {
    if (event.key !== 'Escape') return;
    if (stage?.hasAttribute('data-expanded')) closeFullscreen();
    else if (mobileLayout.matches && shell.dataset.catalogOpen === 'true' && shell.contains(event.target)) {
      setCatalog(false);
      collapse.focus({preventScroll: true});
    }
  }

  function onSystemTheme() { if (prefs.theme === 'system') syncTheme(); }

  function syncTheme() {
    if (!shell) return;
    const next = theme();
    const changed = shell.dataset.theme !== next;
    shell.dataset.theme = next;
    for (const b of themeBar.querySelectorAll('[data-theme]')) {
      b.setAttribute('aria-pressed', String(b.dataset.theme === prefs.theme));
    }
    const map = entry();
    updateOriginal(map);
    if (changed && map.mode === 'iframe' && map.themeSupport) selectMap(map.id, {persist: false, force: true});
  }

  return {
    clear() {
      epoch++;
      document.removeEventListener('fullscreenchange', syncFullscreen);
      document.removeEventListener('keydown', onEscape);
      document.removeEventListener('focusin', keepExpandedFocus);
      mobileLayout?.removeEventListener?.('change', syncLayout);
      systemTheme?.removeEventListener?.('change', onSystemTheme);
      closeFullscreen({restoreFocus: false});
      themeObserver?.disconnect();
      themeObserver = null;
      main?.classList?.remove('dashboard-shell__main--maps');
      releaseInactive();
      main = shell = aside = stage = note = statusEl = checkedEl = attributionEl = null;
      frameHost = fallbackHost = null;
      catalog = collapse = options = original = expand = exit = stageTools = mapTitle = navItems = null;
      mobileLayout = systemTheme = themeBar = notice = null;
    },
    refresh() {
      if (stage) selectMap(entry().id, {persist: false, force: true});
    },
    async mount(target) {
      this.clear();
      main = target;
      main.classList?.add('dashboard-shell__main--maps');
      prefs = readPrefs();
      themeObserver = new MutationObserver(() => { if (prefs.theme === 'system') syncTheme(); });
      if (document.documentElement) themeObserver.observe(document.documentElement, {attributes: true, attributeFilter: ['class']});
      shell = el('section', 'argus-maps');
      shell.dataset.theme = theme();
      systemTheme = window.matchMedia('(prefers-color-scheme: dark)');
      systemTheme.addEventListener?.('change', onSystemTheme);
      mobileLayout = window.matchMedia('(max-width: 800px)');
      mobileLayout.addEventListener?.('change', syncLayout);
      document.addEventListener('fullscreenchange', syncFullscreen);
      document.addEventListener('keydown', onEscape);
      document.addEventListener('focusin', keepExpandedFocus);

      const top = el('header', 'maps-top');
      const heading = el('div', 'maps-heading');
      heading.append(el('h1', '', tr('Карти', 'Maps')));
      statusEl = el('span', 'maps-status', statusLabel('idle', lang()));
      statusEl.setAttribute('role', 'status');
      checkedEl = el('time', 'maps-checked');

      const tools = el('div', 'maps-tools');
      expand = button(tr('На весь екран', 'Fullscreen'), () => void openFullscreen(), 'maps-expand');
      expand.prepend(symbol('expand'));
      expand.setAttribute('aria-pressed', 'false');
      original = el('a', 'maps-original', tr('Оригінал', 'Original'));
      original.setAttribute('aria-label', tr('Оригінал у новій вкладці', 'Original in a new tab'));
      original.target = '_blank';
      original.rel = 'noopener noreferrer';
      const reload = button(tr('Оновити', 'Refresh'), () => this.refresh());
      reload.prepend(symbol('reload'));
      tools.append(reload, expand, original);
      options = el('details', 'maps-options');
      options.append(el('summary', '', tr('Параметри карти', 'Map options')));
      const optionsBody = el('div', 'maps-options-body');
      themeBar = el('div', 'maps-theme');
      themeBar.setAttribute('role', 'group');
      themeBar.setAttribute('aria-label', lang() === 'en' ? 'Map chrome theme' : 'Тема панелі карт');
      for (const [id, label] of [['system', tr('Як у застосунку', 'Follow app')], ['dark', lang() === 'en' ? 'Dark' : 'Темна'], ['light', lang() === 'en' ? 'Light' : 'Світла']]) {
        const b = button(label, () => {
          prefs.theme = id;
          save();
          syncTheme();
        });
        b.dataset.theme = id;
        themeBar.append(b);
      }
      for (const b of themeBar.querySelectorAll('[data-theme]')) {
        b.setAttribute('aria-pressed', String(b.dataset.theme === prefs.theme));
      }
      note = el('p', 'maps-note');
      note.setAttribute('role', 'status');
      optionsBody.append(themeBar, checkedEl, note);
      options.append(optionsBody);
      top.append(heading, tools);
      shell.append(top);

      const picker = el('div', 'maps-picker');
      mapTitle = el('strong', 'maps-selected');
      collapse = button('', () => {
        const open = shell.dataset.catalogOpen !== 'true';
        if (!mobileLayout.matches) {
          prefs.panelCollapsed = !open;
          save();
        }
        setCatalog(open);
        if (open) navItems.get(entry().id)?.focus();
      }, 'maps-collapse');
      collapse.setAttribute('aria-controls', 'argus-map-catalog');
      const selection = el('div', 'maps-selection');
      selection.append(mapTitle, statusEl);
      picker.append(selection, collapse);
      shell.append(picker);

      const body = el('div', 'maps-body');
      aside = el('aside', 'maps-aside');
      stage = el('div', 'maps-stage');
      frameHost = el('div', 'maps-frame-host');
      fallbackHost = el('div', 'maps-fallback-host');
      frameHost.hidden = fallbackHost.hidden = true;
      stageTools = el('div', 'maps-stage-tools');
      exit = button(tr('Вийти з повного екрана', 'Exit fullscreen'), () => closeFullscreen(), 'maps-exit');
      exit.hidden = true;
      stageTools.append(el('strong', 'maps-stage-name'), exit);
      notice = el('p', 'maps-notice');
      notice.setAttribute('aria-hidden', 'true');
      notice.hidden = true;
      stage.append(stageTools, notice, frameHost, fallbackHost);
      attributionEl = el('p', 'maps-attribution');
      stage.append(attributionEl);
      body.append(aside, stage);
      shell.append(body);
      shell.append(options);

      main.replaceChildren(shell);
      renderNav();
      setChecked(null);
      syncLayout();
      selectMap(prefs.mapId, {persist: false, force: true});
    },
  };
}
