/** Trusted ARGUS maps catalog. Integration modes are verified against provider headers. */
export const FRAME_ALLOWLIST = Object.freeze([
  'https://deepstatemap.live',
  'https://alerts.in.ua',
  'https://globalmap.io',
  'https://dimap.live',
  'https://mapa.ua',
  'https://bezsvitla.com.ua',
]);

export const IFRAME_PERMISSIONS = 'accelerometer; clipboard-write; encrypted-media; fullscreen; geolocation; gyroscope; picture-in-picture; web-share';
export const IFRAME_SANDBOX = 'allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-forms allow-downloads';
export const PROBE_TIMEOUT_MS = 8000;
export const LOAD_TIMEOUT_MS = 20000;
export const STORAGE_KEY = 'argus-maps-v1';

/** @typedef {'native'|'iframe'|'external'} MapMode */

/**
 * @type {ReadonlyArray<{
 *   id:string, group:'argus', nameUk:string, nameEn:string,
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
    noteUk: 'Карта ARGUS. OSINT-агрегатор повітряних тривог і відкритих позначок.',
    noteEn: 'ARGUS map. OSINT aggregator for alerts and public markers.',
  },
  {
    id: 'alerts',
    group: 'argus',
    nameUk: 'Карта повітряних тривог',
    nameEn: 'Air-raid alerts map',
    url: 'https://alerts.in.ua/',
    embedUrl: 'https://alerts.in.ua/',
    mode: 'iframe',
    themeSupport: false,
    attribution: 'alerts.in.ua',
    noteUk: 'Інтерактивна карта повітряних тривог відкривається всередині ARGUS.',
    noteEn: 'Interactive air-raid alert map opens inside ARGUS.',
  },
  {
    id: 'mapa-ua',
    group: 'argus',
    nameUk: 'MAPA UA',
    nameEn: 'MAPA UA',
    url: 'https://mapa.ua/#lang=ua&mode=dark',
    embedUrl: 'https://mapa.ua/embed#lang=ua&mode=dark',
    mode: 'iframe',
    themeSupport: true,
    attribution: 'mapa.ua',
    noteUk: 'Офіційний embed mapa.ua (frame-ancestors *) відкривається всередині ARGUS.',
    noteEn: 'Official mapa.ua embed (frame-ancestors *) opens inside ARGUS.',
  },
  {
    id: 'deepstate',
    group: 'argus',
    nameUk: 'DeepStateMap',
    nameEn: 'DeepStateMap',
    url: 'https://deepstatemap.live/#6/49.4383200/32.0526800',
    embedUrl: 'https://deepstatemap.live/#6/49.4383200/32.0526800',
    mode: 'iframe',
    themeSupport: false,
    attribution: 'DeepStateMAP',
    noteUk: 'Мапа лінії зіткнення DeepState відкривається всередині ARGUS.',
    noteEn: 'DeepState front-line map opens inside ARGUS.',
  },
  {
    id: 'globalmap',
    group: 'argus',
    nameUk: 'GlobalMap',
    nameEn: 'GlobalMap',
    url: 'https://globalmap.io/ru/',
    embedUrl: 'https://globalmap.io/ru/',
    mode: 'iframe',
    themeSupport: false,
    attribution: 'globalmap.io',
    noteUk: 'GlobalMap відкривається всередині ARGUS.',
    noteEn: 'GlobalMap opens inside ARGUS.',
  },
  {
    id: 'bezsvitla',
    group: 'argus',
    nameUk: 'Без світла',
    nameEn: 'Bezsvitla',
    url: 'https://bezsvitla.com.ua/',
    embedUrl: 'https://bezsvitla.com.ua/',
    mode: 'iframe',
    themeSupport: false,
    attribution: 'bezsvitla.com.ua',
    noteUk: 'Графіки відключень електроенергії відкриваються всередині ARGUS.',
    noteEn: 'Power-outage schedules open inside ARGUS.',
  },
  {
    id: 'nahr',
    group: 'argus',
    nameUk: 'NAHR Map',
    nameEn: 'NAHR Map',
    url: 'https://map.nahr.uk/#52.308,35.154,6.2&f=drone',
    mode: 'external',
    themeSupport: false,
    attribution: 'NAHR Map',
    noteUk: 'Провайдер забороняє iframe (X-Frame-Options: DENY). Натискання одразу відкриває оригінал у новій вкладці.',
    noteEn: 'Provider forbids iframe (X-Frame-Options: DENY). A click opens the original in a new tab immediately.',
    blockReason: 'x-frame-options-deny',
  },
  {
    id: 'ukrdaily',
    group: 'argus',
    nameUk: 'Ukraine Daily Update',
    nameEn: 'Ukraine Daily Update',
    url: 'https://map.ukrdailyupdate.com/?lat=49.557623&lng=32.038193&z=12&d=20788&c=1&l=0',
    mode: 'external',
    themeSupport: false,
    attribution: 'map.ukrdailyupdate.com',
    noteUk: 'Провайдер блокує iframe (Cloudflare + SAMEORIGIN). Натискання одразу відкриває оригінал у новій вкладці.',
    noteEn: 'Provider blocks iframe (Cloudflare + SAMEORIGIN). A click opens the original in a new tab immediately.',
    blockReason: 'x-frame-options-sameorigin',
  },
  {
    id: 'ria',
    group: 'argus',
    nameUk: 'РІА — інтерактивна карта',
    nameEn: 'RIA interactive map',
    url: 'https://ria.ru/20220622/spetsoperatsiya-1795199102.html?in=t',
    mode: 'external',
    themeSupport: false,
    attribution: 'РИА Новости (російське державне медіа)',
    noteUk: 'Сторінка російського державного медіа. Вбудовування не підтверджено; натискання одразу відкриває оригінал у новій вкладці. Дані не є незалежно перевіреними.',
    noteEn: 'Russian state-media page. Embedding was not verified; a click opens the original in a new tab immediately. Data is not independently verified.',
    disclaimerUk: 'Російське державне медіа. Інформація не є незалежно перевіреною ARGUS і може містити пропаганду.',
    disclaimerEn: 'Russian state media. Information is not independently verified by ARGUS and may include propaganda.',
    blockReason: 'unverified-map-component',
  },
]);

export function mapById(id) {
  return MAPS.find((m) => m.id === id) || null;
}

export function defaultMapId() {
  return 'media';
}

export function themedExternalUrl(entry, theme) {
  if (!entry) return '';
  const mode = theme === 'light' ? 'light' : 'dark';
  const base = entry.embedUrl || entry.url || '';
  if (!base) return '';
  if (entry.id !== 'mapa-ua') return base;
  if (/mode=(dark|light)/.test(base)) return base.replace(/mode=(dark|light)/, 'mode=' + mode);
  return 'https://mapa.ua/embed#lang=ua&mode=' + mode;
}

export function isFrameAllowed(url) {
  try {
    const origin = new URL(url).origin;
    return FRAME_ALLOWLIST.includes(origin);
  } catch {
    return false;
  }
}
