/** Geographic resolution for ARGUS Media map. Unknown places stay unlocated — never invent coords. */

const SENSITIVE = /(обстріл|удар|ракет|шахед|дрон|бпла|фронт|позиці|військ|окупац|війна|combat|missile|shelling|drone)/iu;

/** @type {ReadonlyArray<{keys:string[], label:string, lat:number, lng:number, level:'city'|'region'|'country', confidence:number}>} */
export const GEO_PLACES = Object.freeze([
  {keys:['київ','kyiv','kiev','м. київ'], label:'Київ', lat:50.4501, lng:30.5234, level:'city', confidence:0.92},
  {keys:['київська'], label:'Київська область', lat:50.35, lng:30.55, level:'region', confidence:0.78},
  {keys:['харків','kharkiv'], label:'Харків', lat:49.9935, lng:36.2304, level:'city', confidence:0.92},
  {keys:['харківська'], label:'Харківська область', lat:49.99, lng:36.23, level:'region', confidence:0.78},
  {keys:['одеса','odesa','odessa'], label:'Одеса', lat:46.4825, lng:30.7233, level:'city', confidence:0.92},
  {keys:['одеська'], label:'Одеська область', lat:46.48, lng:30.73, level:'region', confidence:0.78},
  {keys:['дніпро','dnipro','дніпропетровськ'], label:'Дніпро', lat:48.4647, lng:35.0462, level:'city', confidence:0.9},
  {keys:['дніпропетровська'], label:'Дніпропетровська область', lat:48.46, lng:35.04, level:'region', confidence:0.78},
  {keys:['львів','lviv'], label:'Львів', lat:49.8397, lng:24.0297, level:'city', confidence:0.92},
  {keys:['львівська'], label:'Львівська область', lat:49.84, lng:24.03, level:'region', confidence:0.78},
  {keys:['запоріжжя','zaporizhzhia'], label:'Запоріжжя', lat:47.8388, lng:35.1396, level:'city', confidence:0.9},
  {keys:['запорізька'], label:'Запорізька область', lat:47.84, lng:35.14, level:'region', confidence:0.78},
  {keys:['миколаїв','mykolaiv'], label:'Миколаїв', lat:46.975, lng:31.9946, level:'city', confidence:0.9},
  {keys:['миколаївська'], label:'Миколаївська область', lat:46.97, lng:32.0, level:'region', confidence:0.78},
  {keys:['херсон','kherson'], label:'Херсон', lat:46.6354, lng:32.6169, level:'city', confidence:0.9},
  {keys:['херсонська'], label:'Херсонська область', lat:46.64, lng:32.62, level:'region', confidence:0.78},
  {keys:['донецьк','donetsk'], label:'Донецьк', lat:48.0159, lng:37.8028, level:'city', confidence:0.85},
  {keys:['донецька'], label:'Донецька область', lat:48.02, lng:37.8, level:'region', confidence:0.75},
  {keys:['луганськ','luhansk'], label:'Луганськ', lat:48.574, lng:39.3078, level:'city', confidence:0.85},
  {keys:['луганська'], label:'Луганська область', lat:48.57, lng:39.31, level:'region', confidence:0.75},
  {keys:['суми','sumy'], label:'Суми', lat:50.9077, lng:34.7981, level:'city', confidence:0.9},
  {keys:['сумська'], label:'Сумська область', lat:50.91, lng:34.8, level:'region', confidence:0.78},
  {keys:['полтава','poltava'], label:'Полтава', lat:49.5883, lng:34.5514, level:'city', confidence:0.9},
  {keys:['полтавська'], label:'Полтавська область', lat:49.59, lng:34.55, level:'region', confidence:0.78},
  {keys:['чернігів','chernihiv'], label:'Чернігів', lat:51.4982, lng:31.2893, level:'city', confidence:0.9},
  {keys:['чернігівська'], label:'Чернігівська область', lat:51.5, lng:31.29, level:'region', confidence:0.78},
  {keys:['черкаси','cherkasy'], label:'Черкаси', lat:49.4444, lng:32.0598, level:'city', confidence:0.9},
  {keys:['черкаська'], label:'Черкаська область', lat:49.44, lng:32.06, level:'region', confidence:0.78},
  {keys:['вінниця','vinnytsia'], label:'Вінниця', lat:49.2331, lng:28.4682, level:'city', confidence:0.9},
  {keys:['вінницька'], label:'Вінницька область', lat:49.23, lng:28.47, level:'region', confidence:0.78},
  {keys:['житомир','zhytomyr'], label:'Житомир', lat:50.2547, lng:28.6587, level:'city', confidence:0.9},
  {keys:['житомирська'], label:'Житомирська область', lat:50.25, lng:28.66, level:'region', confidence:0.78},
  {keys:['рівне','rivne'], label:'Рівне', lat:50.6199, lng:26.2516, level:'city', confidence:0.9},
  {keys:['рівненська'], label:'Рівненська область', lat:50.62, lng:26.25, level:'region', confidence:0.78},
  {keys:['луцьк','lutsk'], label:'Луцьк', lat:50.7472, lng:25.3254, level:'city', confidence:0.9},
  {keys:['волинська'], label:'Волинська область', lat:50.75, lng:25.33, level:'region', confidence:0.78},
  {keys:['тернопіль','ternopil'], label:'Тернопіль', lat:49.5535, lng:25.5948, level:'city', confidence:0.9},
  {keys:['тернопільська'], label:'Тернопільська область', lat:49.55, lng:25.59, level:'region', confidence:0.78},
  {keys:['івано-франківськ','ivano-frankivsk'], label:'Івано-Франківськ', lat:48.9226, lng:24.7111, level:'city', confidence:0.9},
  {keys:['івано-франківська'], label:'Івано-Франківська область', lat:48.92, lng:24.71, level:'region', confidence:0.78},
  {keys:['ужгород','uzhhorod'], label:'Ужгород', lat:48.6208, lng:22.2879, level:'city', confidence:0.9},
  {keys:['закарпатська'], label:'Закарпатська область', lat:48.62, lng:22.3, level:'region', confidence:0.78},
  {keys:['чернівці','chernivtsi'], label:'Чернівці', lat:48.2917, lng:25.9352, level:'city', confidence:0.9},
  {keys:['чернівецька'], label:'Чернівецька область', lat:48.29, lng:25.93, level:'region', confidence:0.78},
  {keys:['хмельницький','khmelnytskyi'], label:'Хмельницький', lat:49.4229, lng:26.9871, level:'city', confidence:0.9},
  {keys:['хмельницька'], label:'Хмельницька область', lat:49.42, lng:26.99, level:'region', confidence:0.78},
  {keys:['кропивницький','kropyvnytskyi','кіровоград'], label:'Кропивницький', lat:48.5079, lng:32.2623, level:'city', confidence:0.88},
  {keys:['кіровоградська'], label:'Кіровоградська область', lat:48.51, lng:32.26, level:'region', confidence:0.78},
  {keys:['крим','crimea','севастополь','автономна республіка крим'], label:'Крим', lat:45.0, lng:34.0, level:'region', confidence:0.7},
  {keys:['україна','ukraine'], label:'Україна', lat:48.3794, lng:31.1656, level:'country', confidence:0.45},
  {keys:['польща','poland','polska'], label:'Польща', lat:52.2297, lng:21.0122, level:'country', confidence:0.55},
  {keys:['німеччина','germany','deutschland'], label:'Німеччина', lat:52.52, lng:13.405, level:'country', confidence:0.55},
  {keys:['сша','usa','united states','америка'], label:'США', lat:38.9072, lng:-77.0369, level:'country', confidence:0.5},
  {keys:['велика британія','britain','united kingdom','london'], label:'Велика Британія', lat:51.5074, lng:-0.1278, level:'country', confidence:0.5},
]);

const REGION_OF_CITY = Object.freeze({
  'Київ':'Київська область','Харків':'Харківська область','Одеса':'Одеська область','Дніпро':'Дніпропетровська область',
  'Львів':'Львівська область','Запоріжжя':'Запорізька область','Миколаїв':'Миколаївська область','Херсон':'Херсонська область',
  'Донецьк':'Донецька область','Луганськ':'Луганська область','Суми':'Сумська область','Полтава':'Полтавська область',
  'Чернігів':'Чернігівська область','Черкаси':'Черкаська область','Вінниця':'Вінницька область','Житомир':'Житомирська область',
  'Рівне':'Рівненська область','Луцьк':'Волинська область','Тернопіль':'Тернопільська область',
  'Івано-Франківськ':'Івано-Франківська область','Ужгород':'Закарпатська область',
  'Чернівці':'Чернівецька область','Хмельницький':'Хмельницька область','Кропивницький':'Кіровоградська область',
});

function normalize(value) {
  return String(value || '').normalize('NFC').toLocaleLowerCase('uk').trim();
}

const keyPatterns = new Map();
function containsKey(raw, key) {
  if (!key) return false;
  if (raw === key) return true;
  let pattern = keyPatterns.get(key);
  if (!pattern) {
    const escaped = key.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    pattern = new RegExp(`(?:^|[^\\p{L}\\p{N}])${escaped}(?:$|[^\\p{L}\\p{N}])`, 'u');
    keyPatterns.set(key, pattern);
  }
  return pattern.test(raw);
}

function placeScore(place, key, raw) {
  const level = place.level === 'city' ? 3 : place.level === 'region' ? 2 : 1;
  return (raw === key ? 1000 : 0) + level * 100 + key.length;
}

export function isSensitiveText(...parts) {
  return parts.some((part) => SENSITIVE.test(String(part || '')));
}

export function resolvePlace(region, {sensitive = false} = {}) {
  const raw = normalize(region);
  if (!raw) return null;
  let best = null;
  let bestScore = -1;
  for (const place of GEO_PLACES) {
    for (const key of place.keys) {
      if (!containsKey(raw, key)) continue;
      const score = placeScore(place, key, raw);
      if (score > bestScore) {
        best = place;
        bestScore = score;
      }
    }
  }
  if (best) {
    const place = best;
    if (sensitive && place.level === 'city') {
      const regionLabel = REGION_OF_CITY[place.label];
      const regionPlace = regionLabel && GEO_PLACES.find((p) => p.label === regionLabel && p.level === 'region');
      if (regionPlace) {
        return {
          id: regionPlace.label,
          label: regionPlace.label,
          lat: regionPlace.lat,
          lng: regionPlace.lng,
          level: 'region',
          confidence: Math.min(regionPlace.confidence, 0.65),
          aggregated: true,
        };
      }
    }
    return {
      id: place.label,
      label: place.label,
      lat: place.lat,
      lng: place.lng,
      level: place.level,
      confidence: place.confidence,
      aggregated: false,
    };
  }
  return null;
}

export function aggregateGeoPosts(posts, {maxPoints = 250} = {}) {
  const buckets = new Map();
  let unlocated = 0;
  const days = new Map();
  const platforms = new Map();
  const categories = new Map();
  for (const post of posts) {
    const sensitive = isSensitiveText(post.title, post.text, post.category);
    const place = resolvePlace(post.region, {sensitive});
    const day = String(post.publicationDay || '').slice(0, 10);
    if (/^\d{4}-\d{2}-\d{2}$/.test(day)) days.set(day, (days.get(day) || 0) + 1);
    if (post.platform) platforms.set(post.platform, (platforms.get(post.platform) || 0) + 1);
    if (post.category) categories.set(post.category, (categories.get(post.category) || 0) + 1);
    if (!place || place.confidence < 0.4) {
      unlocated++;
      continue;
    }
    if (!buckets.has(place.id)) {
      buckets.set(place.id, {
        id: place.id,
        label: place.label,
        lat: place.lat,
        lng: place.lng,
        level: place.level,
        confidence: place.confidence,
        aggregated: place.aggregated,
        count: 0,
        sampleIds: [],
      });
    }
    const bucket = buckets.get(place.id);
    bucket.count++;
    bucket.confidence = Math.min(bucket.confidence, place.confidence);
    if (place.aggregated) bucket.aggregated = true;
    if (bucket.sampleIds.length < 8) bucket.sampleIds.push(post.id);
  }
  const points = [...buckets.values()]
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, 'uk'))
    .slice(0, maxPoints);
  return {
    points,
    unlocated,
    located: points.reduce((n, p) => n + p.count, 0),
    days: [...days.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([date, count]) => ({date, count})),
    platforms: [...platforms.entries()].map(([id, count]) => ({id, count})).sort((a, b) => b.count - a.count),
    categories: [...categories.entries()].map(([id, count]) => ({id, count})).sort((a, b) => b.count - a.count),
  };
}
