import {
  IFRAME_PERMISSIONS, IFRAME_SANDBOX, LOAD_TIMEOUT_MS, MAPS, PROBE_TIMEOUT_MS,
  isFrameAllowed, mapById,
} from './maps-catalog.mjs';
import {
  catalogGroups, formatCheckedAt, mapModeLabel, openUrlFor, probeReachability, readPrefs, resolveTheme,
  statusLabel, writePrefs,
} from './maps-core.mjs';
import {createMediaMap} from './media-map.mjs';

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

export function createMaps(drive, {response} = {}) {
  let main, prefs = readPrefs(), shell, aside, stage, note, statusEl, checkedEl, attributionEl;
  let frameHost, fallbackHost, mediaHost, activeFrame = null, mediaMap = null, themeObserver = null;
  let loadTimer = null, epoch = 0, probe = {ok: null, at: null};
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
    statusEl.textContent = statusLabel(status, lang());
  }
  function setChecked(at = probe.at) {
    if (!checkedEl) return;
    checkedEl.textContent = (lang() === 'en' ? 'Last check: ' : 'Остання перевірка: ') + formatCheckedAt(at, lang());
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
  function destroyMedia() {
    mediaMap?.clear();
    mediaMap = null;
    if (mediaHost) mediaHost.replaceChildren();
  }
  function releaseInactive() {
    destroyFrame();
    destroyMedia();
    if (fallbackHost) fallbackHost.hidden = true;
    if (frameHost) frameHost.hidden = true;
    if (mediaHost) mediaHost.hidden = true;
  }

  async function checkAvailability(map) {
    setStatus('checking');
    if (map.mode === 'native') {
      probe = {ok: true, at: new Date().toISOString()};
      setChecked();
      setStatus('ready');
      return probe;
    }
    if (map.mode === 'external') {
      const result = await probeReachability(openUrlFor(map, theme()), {timeoutMs: PROBE_TIMEOUT_MS});
      probe = result;
      setChecked();
      setStatus(result.ok ? 'blocked' : 'unavailable');
      return result;
    }
    const url = map.embedUrl || map.url;
    const result = await probeReachability(url, {timeoutMs: PROBE_TIMEOUT_MS});
    probe = result;
    setChecked();
    setStatus(result.ok ? 'loading' : 'unavailable');
    return result;
  }

  function showFallback(map, reason) {
    destroyFrame();
    destroyMedia();
    frameHost.hidden = true;
    mediaHost.hidden = true;
    fallbackHost.hidden = false;
    fallbackHost.replaceChildren();
    const card = el('div', 'maps-fallback');
    card.append(el('h2', '', map.nameUk));
    if (map.disclaimerUk) card.append(el('p', 'maps-disclaimer', map.disclaimerUk));
    const external = map.mode === 'external';
    card.append(el('p', '', reason || (external
      ? (lang() === 'en'
        ? 'This provider forbids embedding. The original opens in a new tab.'
        : 'Провайдер забороняє вбудовування. Оригінал відкривається в новій вкладці.')
      : map.noteUk)));
    card.append(el('p', 'maps-attr', map.attribution));
    const url = openUrlFor(map, theme());
    if (url) {
      const open = el('a', 'maps-primary', lang() === 'en' ? 'Open original resource' : 'Відкрити оригінальний ресурс');
      open.href = url;
      open.target = '_blank';
      open.rel = 'noopener noreferrer';
      card.append(open);
    }
    fallbackHost.append(card);
    setStatus(external ? 'external' : 'unavailable');
  }

  function openOriginal(map = entry()) {
    const url = openUrlFor(map, theme());
    if (!url) return;
    window.open(url, '_blank', 'noopener,noreferrer');
  }

  function mountNative(map) {
    destroyFrame();
    fallbackHost.hidden = true;
    frameHost.hidden = true;
    mediaHost.hidden = false;
    mediaMap = createMediaMap({
      response: response || ((path) => globalThis.ArgusCloud?.response?.(path)),
      theme: theme(),
    });
    void mediaMap.mount(mediaHost, {theme: theme()});
    attributionEl.textContent = map.attribution;
    setStatus('ready');
  }

  function mountIframe(map) {
    destroyMedia();
    fallbackHost.hidden = true;
    mediaHost.hidden = true;
    frameHost.hidden = false;
    const url = openUrlFor(map, theme()) || map.embedUrl || map.url;
    if (!isFrameAllowed(url)) {
      showFallback(map, lang() === 'en'
        ? 'This domain is outside the ARGUS frame allowlist.'
        : 'Цей домен поза allowlist iframe ARGUS.');
      return;
    }
    destroyFrame();
    setStatus('loading');
    const frame = el('iframe', 'maps-frame');
    frame.title = map.nameUk;
    frame.loading = 'lazy';
    frame.referrerPolicy = 'no-referrer';
    frame.allow = IFRAME_PERMISSIONS;
    frame.setAttribute('sandbox', IFRAME_SANDBOX);
    frame.setAttribute('allowfullscreen', '');
    activeFrame = frame;
    frameHost.append(frame);
    const current = epoch;
    loadTimer = setTimeout(() => {
      if (current !== epoch || !alive() || activeFrame !== frame) return;
      setStatus('blank');
      if (note) note.textContent = lang() === 'en'
        ? 'The embed is taking too long or may be blank. Use Open original.'
        : 'Вбудовування довго не відповідає або може бути порожнім. Відкрийте оригінал.';
    }, LOAD_TIMEOUT_MS);
    frame.onload = () => {
      if (current !== epoch || activeFrame !== frame) return;
      if (loadTimer) { clearTimeout(loadTimer); loadTimer = null; }
      probe = {ok: true, at: new Date().toISOString()};
      setChecked();
      setStatus('ready');
      if (note) note.textContent = lang() === 'en'
        ? 'If the frame is blank, the provider blocked embedding in this browser — open the original.'
        : 'Якщо кадр порожній, провайдер заблокував вбудовування в цьому браузері — відкрийте оригінал.';
    };
    frame.onerror = () => {
      if (current !== epoch || activeFrame !== frame) return;
      showFallback(map, lang() === 'en' ? 'iframe failed to load.' : 'Не вдалося завантажити iframe.');
    };
    // Assign src after listeners so the first paint is tracked.
    frame.src = url;
    attributionEl.textContent = map.attribution;
  }

  async function selectMap(id, {persist = true} = {}) {
    const map = mapById(id) || MAPS[0];
    prefs.mapId = map.id;
    if (persist) save();
    epoch++;
    releaseInactive();
    renderNav();
    attributionEl.textContent = map.attribution;
    if (note) {
      note.textContent = map.disclaimerUk ? map.disclaimerUk + ' ' + map.noteUk : map.noteUk;
    }
    if (map.mode === 'external') {
      showFallback(map);
      return;
    }
    await checkAvailability(map);
    if (!alive()) return;
    if (map.mode === 'native') mountNative(map);
    else if (map.mode === 'iframe') mountIframe(map);
    else showFallback(map);
  }

  function renderNav() {
    aside.replaceChildren();
    const collapse = button(prefs.panelCollapsed ? '»' : '«', () => {
      prefs.panelCollapsed = !prefs.panelCollapsed;
      save();
      shell.dataset.collapsed = String(prefs.panelCollapsed);
      collapse.textContent = prefs.panelCollapsed ? '»' : '«';
      collapse.setAttribute('aria-expanded', String(!prefs.panelCollapsed));
    }, 'maps-collapse');
    collapse.setAttribute('aria-label', lang() === 'en' ? 'Toggle map list' : 'Згорнути панель карт');
    collapse.setAttribute('aria-expanded', String(!prefs.panelCollapsed));
    aside.append(collapse);
    const nav = el('nav', 'maps-nav');
    nav.setAttribute('aria-label', lang() === 'en' ? 'Map catalog' : 'Каталог карт');
    for (const group of catalogGroups()) {
      nav.append(el('h2', 'maps-group', lang() === 'en' ? group.labelEn : group.labelUk));
      for (const map of group.items) {
        const b = button('', () => {
          if (map.mode === 'external') openOriginal(map);
          void selectMap(map.id);
        }, 'maps-item');
        b.setAttribute('aria-pressed', String(map.id === prefs.mapId));
        b.append(el('strong', '', lang() === 'en' ? map.nameEn : map.nameUk));
        b.append(el('small', '', mapModeLabel(map, lang())));
        nav.append(b);
      }
    }
    aside.append(nav);
  }

  function syncThemeButtons(bar) {
    for (const b of bar.querySelectorAll('[data-theme]')) {
      b.setAttribute('aria-pressed', String(b.dataset.theme === prefs.theme));
    }
  }

  return {
    clear() {
      epoch++;
      themeObserver?.disconnect();
      themeObserver = null;
      main?.classList?.remove('dashboard-shell__main--maps');
      releaseInactive();
      main = shell = aside = stage = note = statusEl = checkedEl = attributionEl = null;
      frameHost = fallbackHost = mediaHost = null;
    },
    refreshArchive() {
      if (entry().mode === 'native') mediaMap?.refresh();
    },
    async refresh() {
      const map = entry();
      if (map.mode === 'native') {
        mediaMap?.refresh();
        probe = {ok: true, at: new Date().toISOString()};
        setChecked();
        setStatus('ready');
        return;
      }
      if (map.mode === 'iframe' && activeFrame) {
        const url = activeFrame.src;
        setStatus('loading');
        activeFrame.src = 'about:blank';
        activeFrame.src = url;
        await checkAvailability(map);
        return;
      }
      await selectMap(map.id, {persist: false});
    },
    async mount(target) {
      this.clear();
      main = target;
      main.classList?.add('dashboard-shell__main--maps');
      prefs = readPrefs();
      themeObserver?.disconnect();
      themeObserver = new MutationObserver(() => {
        if (prefs.theme !== 'system' || !shell) return;
        const next = theme();
        if (shell.dataset.theme === next) return;
        shell.dataset.theme = next;
        if (entry().mode === 'native') mediaMap?.setTheme(next);
      });
      if (document.documentElement) themeObserver.observe(document.documentElement, {attributes: true, attributeFilter: ['class']});
      shell = el('section', 'argus-maps');
      shell.dataset.collapsed = String(prefs.panelCollapsed);
      shell.dataset.theme = theme();

      const top = el('header', 'maps-top');
      const heading = el('div');
      heading.append(el('p', 'maps-eyebrow', 'ARGUS / MAPS'), el('h1', '', lang() === 'en' ? 'Maps' : 'Карти'));
      statusEl = el('span', 'maps-status', statusLabel('idle', lang()));
      checkedEl = el('span', 'maps-checked');
      heading.append(statusEl, checkedEl);
      top.append(heading);

      const tools = el('div', 'maps-tools');
      tools.append(
        button(lang() === 'en' ? 'Refresh' : 'Оновити', () => void this.refresh()),
        button(lang() === 'en' ? 'Open original' : 'Оригінал ↗', () => openOriginal()),
        button(lang() === 'en' ? 'Fullscreen' : '⛶ На весь екран', () => {
          const node = stage;
          const req = node.requestFullscreen?.() || shell.requestFullscreen?.();
          Promise.resolve(req).catch(() => {
            if (note) note.textContent = lang() === 'en'
              ? 'Fullscreen is unavailable in this browser.'
              : 'Повноекранний режим недоступний у цьому браузері.';
          });
        }),
      );
      const themeBar = el('div', 'maps-theme');
      themeBar.setAttribute('aria-label', lang() === 'en' ? 'Map chrome theme' : 'Тема панелі карт');
      for (const [id, label] of [['system', 'Auto'], ['dark', lang() === 'en' ? 'Dark' : 'Темна'], ['light', lang() === 'en' ? 'Light' : 'Світла']]) {
        const b = button(label, () => {
          prefs.theme = id;
          save();
          shell.dataset.theme = theme();
          syncThemeButtons(themeBar);
          const map = entry();
          if (map.mode === 'native') mediaMap?.setTheme?.(theme());
          else if (map.mode === 'iframe' && map.themeSupport) void selectMap(map.id, {persist: false});
          else if (map.mode === 'external' && map.themeSupport) showFallback(map);
        });
        b.dataset.theme = id;
        themeBar.append(b);
      }
      syncThemeButtons(themeBar);
      tools.append(themeBar);
      top.append(tools);
      shell.append(top);

      note = el('p', 'maps-note');
      note.setAttribute('role', 'status');
      shell.append(note);

      const body = el('div', 'maps-body');
      aside = el('aside', 'maps-aside');
      stage = el('div', 'maps-stage');
      frameHost = el('div', 'maps-frame-host');
      mediaHost = el('div', 'maps-media-host');
      fallbackHost = el('div', 'maps-fallback-host');
      frameHost.hidden = mediaHost.hidden = fallbackHost.hidden = true;
      stage.append(frameHost, mediaHost, fallbackHost);
      attributionEl = el('p', 'maps-attribution');
      stage.append(attributionEl);
      body.append(aside, stage);
      shell.append(body);
      shell.append(el('p', 'maps-footnote',
        lang() === 'en'
          ? 'Maps open inside ARGUS only when the provider allows embedding. ARGUS does not bypass X-Frame-Options or CSP.'
          : 'Карти відкриваються всередині ARGUS лише якщо провайдер дозволяє вбудовування. ARGUS не обходить X-Frame-Options і CSP.'));

      main.replaceChildren(shell);
      renderNav();
      setChecked(null);
      await selectMap(prefs.mapId, {persist: false});
    },
  };
}
