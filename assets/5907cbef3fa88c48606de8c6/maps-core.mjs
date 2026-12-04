import {MAPS, STORAGE_KEY, defaultMapId, mapById, themedExternalUrl} from './maps-catalog.mjs';

export function readPrefs(storage = globalThis.localStorage, key = STORAGE_KEY) {
  const fallback = {mapId: defaultMapId(), panelCollapsed: false, theme: 'system'};
  try {
    const raw = storage?.getItem?.(key);
    if (!raw) return {...fallback};
    const parsed = JSON.parse(raw);
    const mapId = mapById(parsed.mapId) ? parsed.mapId : fallback.mapId;
    return {
      mapId,
      panelCollapsed: Boolean(parsed.panelCollapsed),
      theme: ['light', 'dark', 'system'].includes(parsed.theme) ? parsed.theme : fallback.theme,
    };
  } catch {
    return {...fallback};
  }
}

export function writePrefs(prefs, storage = globalThis.localStorage, key = STORAGE_KEY) {
  try {
    storage?.setItem?.(key, JSON.stringify({
      mapId: mapById(prefs.mapId) ? prefs.mapId : defaultMapId(),
      panelCollapsed: Boolean(prefs.panelCollapsed),
      theme: ['light', 'dark', 'system'].includes(prefs.theme) ? prefs.theme : 'system',
    }));
    return true;
  } catch {
    return false;
  }
}

export function resolveTheme(pref, matchMedia = globalThis.matchMedia, root = globalThis.document?.documentElement) {
  if (pref === 'light' || pref === 'dark') return pref;
  if (root?.classList?.contains('dark')) return 'dark';
  if (root?.classList?.contains('light')) return 'light';
  try {
    return matchMedia?.('(prefers-color-scheme: dark)')?.matches ? 'dark' : 'light';
  } catch {
    return 'dark';
  }
}

export function openUrlFor(entry, theme) {
  if (!entry) return '';
  if (entry.mode === 'native') return '';
  return themedExternalUrl(entry, theme) || entry.url || entry.embedUrl || '';
}

export function catalogGroups() {
  return [
    {id: 'argus', labelUk: 'Карти ARGUS', labelEn: 'ARGUS maps', items: [...MAPS]},
  ];
}

export function mapModeLabel(map, lang = 'uk') {
  if (!map) return '';
  if (map.mode === 'native') return 'ARGUS';
  if (map.mode === 'iframe') return lang === 'en' ? 'in ARGUS' : 'в ARGUS';
  return lang === 'en' ? 'new tab' : 'нова вкладка';
}

export function statusLabel(status, lang = 'uk') {
  const uk = {
    idle: 'Очікування',
    checking: 'Перевірка…',
    loading: 'Завантаження…',
    ready: 'Доступна',
    frame: 'Кадр завантажено',
    external: 'Відкрито в новій вкладці',
    unavailable: 'Недоступна',
    blocked: 'Вбудовування заборонене',
    blank: 'Підозра на порожній кадр',
  };
  const en = {
    idle: 'Idle',
    checking: 'Checking…',
    loading: 'Loading…',
    ready: 'Available',
    frame: 'Frame loaded',
    external: 'Opened in a new tab',
    unavailable: 'Unavailable',
    blocked: 'Embedding blocked',
    blank: 'Possible blank frame',
  };
  return (lang === 'en' ? en : uk)[status] || status;
}

/** Probe reachability without reading cross-origin body. */
export async function probeReachability(url, {fetchImpl = fetch, timeoutMs = 8000, now = Date.now} = {}) {
  if (!url) return {ok: true, at: new Date(now()).toISOString(), mode: 'native'};
  const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  try {
    await fetchImpl(url, {method: 'GET', mode: 'no-cors', cache: 'no-store', signal: ctrl?.signal, referrerPolicy: 'no-referrer'});
    return {ok: true, at: new Date(now()).toISOString(), mode: 'opaque'};
  } catch {
    return {ok: false, at: new Date(now()).toISOString(), mode: 'error'};
  } finally {
    if (timer) clearTimeout(timer);
  }
}

export function formatCheckedAt(iso, lang = 'uk') {
  if (!iso) return lang === 'en' ? 'Not checked yet' : 'Ще не перевірялося';
  try {
    return new Date(iso).toLocaleString(lang === 'en' ? 'en-GB' : 'uk-UA');
  } catch {
    return iso;
  }
}
