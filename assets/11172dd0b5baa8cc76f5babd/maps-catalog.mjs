/** Trusted ARGUS maps catalog. Integration modes are verified against provider headers. */
export const FRAME_ALLOWLIST = Object.freeze([
  'https://deepstatemap.live',
  'https://alerts.in.ua',
  'https://globalmap.io',
  'https://dimap.live',
]);

export const IFRAME_PERMISSIONS = 'accelerometer; clipboard-write; encrypted-media; fullscreen; geolocation; gyroscope; picture-in-picture; web-share';
export const IFRAME_SANDBOX = 'allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-forms allow-downloads';
export const PROBE_TIMEOUT_MS = 8000;
export const LOAD_TIMEOUT_MS = 20000;
export const STORAGE_KEY = 'argus-maps-v1';

/** @typedef {'native'|'iframe'|'external'} MapMode */

/**
 * @type {ReadonlyArray<{
 *   id:string, group:'argus'|'external', nameUk:string, nameEn:string,
 *   url:string, embedUrl?:string, mode:MapMode, themeSupport?:boolean,
 *   attribution:string, noteUk:string, noteEn:string, disclaimerUk?:string, disclaimerEn?:string,
 *   blockReason?:string
 * }>}
 */
export const MAPS = Object.freeze([
  {
    id: 'media',
    group: 'argus',
    nameUk: 'Медіакарта',
    nameEn: 'Media map',
    url: '',
    mode: 'native',
    themeSupport: true,
    attribution: 'ARGUS Media map · MapLibre GL · Tiles © Esri · © OpenStreetMap contributors',
    noteUk: 'Власна медіакарта ARGUS: кластери, теплова карта та фільтри над архівом. Невідомі місця без координат. Не є оперативним військовим трекером.',
    noteEn: 'Native ARGUS media map: clusters, heatmap and archive filters. Unknown places stay unlocated. Not an operational military tracker.',
  },
  {
    id: 'dimap',
    group: 'argus',
    nameUk: 'DiMap',
    nameEn: 'DiMap',
    url: 'https://dimap.live/',
    embedUrl: 'https://dimap.live/',
    mode: 'iframe',
    themeSupport: true,
    attribution: 'DIMAP.LIVE · OSINT aggregator · OpenFreeMap / © OpenStreetMap',
    noteUk: 'Існуюча карта ARGUS. OSINT-агрегатор повітряних тривог і відкритих позначок.',
    noteEn: 'Existing ARGUS map. OSINT aggregator for alerts and public markers.',
  },
  {
    id: 'nahr',
    group: 'external',
    nameUk: 'NAHR Map',
    nameEn: 'NAHR Map',
    url: 'https://map.nahr.uk/#52.308,35.154,6.2&f=drone',
    mode: 'external',
    themeSupport: false,
    attribution: 'NAHR Map',
    noteUk: 'Вбудовування заборонене провайдером (X-Frame-Options: DENY, frame-ancestors none).',
    noteEn: 'Embedding blocked by the provider (X-Frame-Options: DENY, frame-ancestors none).',
    blockReason: 'x-frame-options-deny',
  },
  {
    id: 'mapa-ua',
    group: 'external',
    nameUk: 'MAPA UA',
    nameEn: 'MAPA UA',
    url: 'https://mapa.ua/#lang=ua&mode=dark',
    mode: 'external',
    themeSupport: true,
    attribution: 'mapa.ua',
    noteUk: 'Вбудовування обмежене (X-Frame-Options: SAMEORIGIN). Відкрийте оригінал; mode=dark|light підтримується в URL.',
    noteEn: 'Embedding limited (X-Frame-Options: SAMEORIGIN). Open the original; mode=dark|light is URL-supported.',
    blockReason: 'x-frame-options-sameorigin',
  },
  {
    id: 'alerts',
    group: 'external',
    nameUk: 'Карта повітряних тривог',
    nameEn: 'Air-raid alerts map',
    url: 'https://alerts.in.ua/',
    embedUrl: 'https://alerts.in.ua/',
    mode: 'iframe',
    themeSupport: false,
    attribution: 'alerts.in.ua',
    noteUk: 'Офіційна інтерактивна карта повітряних тривог. Без X-Frame-Options у відповіді провайдера.',
    noteEn: 'Official interactive air-raid alert map. Provider response has no X-Frame-Options.',
  },
  {
    id: 'deepstate',
    group: 'external',
    nameUk: 'DeepStateMap',
    nameEn: 'DeepStateMap',
    url: 'https://deepstatemap.live/#6/49.4383200/32.0526800',
    embedUrl: 'https://deepstatemap.live/#6/49.4383200/32.0526800',
    mode: 'iframe',
    themeSupport: false,
    attribution: 'DeepStateMAP',
    noteUk: 'Мапа лінії зіткнення DeepState. Без X-Frame-Options у відповіді провайдера.',
    noteEn: 'DeepState front-line map. Provider response has no X-Frame-Options.',
  },
  {
    id: 'ukrdaily',
    group: 'external',
    nameUk: 'Ukraine Daily Update',
    nameEn: 'Ukraine Daily Update',
    url: 'https://map.ukrdailyupdate.com/?lat=49.557623&lng=32.038193&z=12&d=20788&c=1&l=0',
    mode: 'external',
    themeSupport: false,
    attribution: 'map.ukrdailyupdate.com',
    noteUk: 'Вбудовування недоступне (Cloudflare challenge + X-Frame-Options: SAMEORIGIN).',
    noteEn: 'Embedding unavailable (Cloudflare challenge + X-Frame-Options: SAMEORIGIN).',
    blockReason: 'x-frame-options-sameorigin',
  },
  {
    id: 'ria',
    group: 'external',
    nameUk: 'РІА — інтерактивна карта',
    nameEn: 'RIA interactive map',
    url: 'https://ria.ru/20220622/spetsoperatsiya-1795199102.html?in=t',
    mode: 'external',
    themeSupport: false,
    attribution: 'РИА Новости (російське державне медіа)',
    noteUk: 'Сторінка новини російського державного медіа. Інтерактивний картографічний компонент із цього середовища не підтверджено; дані не є незалежно перевіреними.',
    noteEn: 'Russian state-media news page. An interactive map component was not verified from this environment; data is not independently verified.',
    disclaimerUk: 'Російське державне медіа. Інформація не є незалежно перевіреною ARGUS і може містити пропаганду.',
    disclaimerEn: 'Russian state media. Information is not independently verified by ARGUS and may include propaganda.',
    blockReason: 'unverified-map-component',
  },
  {
    id: 'globalmap',
    group: 'external',
    nameUk: 'GlobalMap',
    nameEn: 'GlobalMap',
    url: 'https://globalmap.io/ru/',
    embedUrl: 'https://globalmap.io/ru/',
    mode: 'iframe',
    themeSupport: false,
    attribution: 'globalmap.io',
    noteUk: 'Глобальна інтерактивна карта. Без X-Frame-Options у відповіді провайдера.',
    noteEn: 'Global interactive map. Provider response has no X-Frame-Options.',
  },
]);

export function mapById(id) {
  return MAPS.find((m) => m.id === id) || null;
}

export function defaultMapId() {
  return 'media';
}

export function themedExternalUrl(entry, theme) {
  if (!entry?.url) return '';
  if (entry.id !== 'mapa-ua') return entry.url;
  const mode = theme === 'light' ? 'light' : 'dark';
  return entry.url.replace(/mode=(dark|light)/, 'mode=' + mode);
}

export function isFrameAllowed(url) {
  try {
    const origin = new URL(url).origin;
    return FRAME_ALLOWLIST.includes(origin);
  } catch {
    return false;
  }
}
