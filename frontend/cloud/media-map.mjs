/** Native ARGUS Media map: archive posts plotted by region centroids (no military tracking). */
const REGION_POINTS = [
  ['Київ', 50.45, 30.52], ['м. Київ', 50.45, 30.52], ['Київська', 50.35, 30.55],
  ['Харків', 49.99, 36.23], ['Харківська', 49.99, 36.23],
  ['Одеса', 46.48, 30.73], ['Одеська', 46.48, 30.73],
  ['Дніпро', 48.46, 35.04], ['Дніпропетровська', 48.46, 35.04],
  ['Львів', 49.84, 24.03], ['Львівська', 49.84, 24.03],
  ['Запоріжжя', 47.84, 35.14], ['Запорізька', 47.84, 35.14],
  ['Миколаїв', 46.97, 32.0], ['Миколаївська', 46.97, 32.0],
  ['Херсон', 46.64, 32.62], ['Херсонська', 46.64, 32.62],
  ['Донецьк', 48.02, 37.8], ['Донецька', 48.02, 37.8],
  ['Луганськ', 48.57, 39.31], ['Луганська', 48.57, 39.31],
  ['Суми', 50.91, 34.8], ['Сумська', 50.91, 34.8],
  ['Полтава', 49.59, 34.55], ['Полтавська', 49.59, 34.55],
  ['Чернігів', 51.5, 31.29], ['Чернігівська', 51.5, 31.29],
  ['Черкаси', 49.44, 32.06], ['Черкаська', 49.44, 32.06],
  ['Вінниця', 49.23, 28.47], ['Вінницька', 49.23, 28.47],
  ['Житомир', 50.25, 28.66], ['Житомирська', 50.25, 28.66],
  ['Рівне', 50.62, 26.25], ['Рівненська', 50.62, 26.25],
  ['Волинь', 50.75, 25.33], ['Волинська', 50.75, 25.33],
  ['Тернопіль', 49.55, 25.59], ['Тернопільська', 49.55, 25.59],
  ['Івано-Франківськ', 48.92, 24.71], ['Івано-Франківська', 48.92, 24.71],
  ['Закарпаття', 48.62, 22.3], ['Закарпатська', 48.62, 22.3],
  ['Чернівці', 48.29, 25.93], ['Чернівецька', 48.29, 25.93],
  ['Хмельницький', 49.42, 26.99], ['Хмельницька', 49.42, 26.99],
  ['Кіровоград', 48.51, 32.26], ['Кіровоградська', 48.51, 32.26], ['Кропивницький', 48.51, 32.26],
  ['Крим', 45.0, 34.0], ['Автономна Республіка Крим', 45.0, 34.0], ['Севастополь', 44.62, 33.52],
];

const CATEGORIES = [
  {id: 'all', label: 'Усі', color: '#69dfbf'},
  {id: 'dsns', label: 'ДСНС', color: '#f4b580'},
  {id: 'general', label: 'Загальні', color: '#82baa9'},
];

const el = (tag, cls = '', text = '') => {
  const n = document.createElement(tag);
  n.className = cls;
  if (text) n.textContent = text;
  return n;
};

function project(lat, lng, width, height) {
  const west = 22.0, east = 40.2, south = 44.2, north = 52.4;
  const x = ((lng - west) / (east - west)) * width;
  const y = ((north - lat) / (north - south)) * height;
  return [x, y];
}

function matchRegion(name) {
  const raw = String(name || '').trim();
  if (!raw) return null;
  for (const [label, lat, lng] of REGION_POINTS) {
    if (raw === label || raw.includes(label) || label.includes(raw.replace(/ область$/i, ''))) {
      return {label, lat, lng};
    }
  }
  return null;
}

function postsFromResponse(raw) {
  try {
    const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
    const body = parsed?.body || parsed;
    return Array.isArray(body?.posts) ? body.posts : Array.isArray(body?.items) ? body.items : [];
  } catch {
    return [];
  }
}

export function createMediaMap({response} = {}) {
  let root, stage, list, summary, scope = 'all', selected = null, points = [];

  function load() {
    const query = scope === 'all' ? '/api/posts?limit=400' : '/api/posts?limit=400&origin=' + encodeURIComponent(scope);
    const posts = typeof response === 'function' ? postsFromResponse(response(query)) : [];
    const grouped = new Map();
    for (const post of posts) {
      const region = matchRegion(post.region || post.location);
      if (!region) continue;
      const key = region.label;
      if (!grouped.has(key)) grouped.set(key, {region, posts: []});
      grouped.get(key).posts.push(post);
    }
    points = [...grouped.values()].map((g) => ({
      id: g.region.label,
      label: g.region.label,
      lat: g.region.lat,
      lng: g.region.lng,
      count: g.posts.length,
      posts: g.posts.slice(0, 40),
      origin: g.posts.some((p) => p.origin === 'dsns') ? 'dsns' : 'general',
    }));
    if (scope === 'dsns') points = points.filter((p) => p.origin === 'dsns' || p.posts.some((x) => x.origin === 'dsns'));
    if (scope === 'general') points = points.filter((p) => p.posts.some((x) => x.origin !== 'dsns'));
    renderStage();
    renderList();
    summary.textContent = points.length
      ? `${points.reduce((n, p) => n + p.count, 0)} публікацій із регіоном · ${points.length} точок`
      : 'Немає публікацій із розпізнаним регіоном у поточному архіві.';
  }

  function renderStage() {
    const width = 900, height = 560;
    stage.replaceChildren();
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('class', 'media-map-svg');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'Медіакарта ARGUS');
    const bg = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    bg.setAttribute('width', String(width));
    bg.setAttribute('height', String(height));
    bg.setAttribute('class', 'media-map-bg');
    svg.append(bg);
    const outline = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    outline.setAttribute('class', 'media-map-outline');
    outline.setAttribute('d', 'M120,120 C180,70 280,55 360,70 C450,40 540,55 620,90 C700,70 780,110 820,170 C860,250 850,340 800,400 C740,470 640,500 540,510 C430,530 320,510 240,470 C160,430 110,340 100,250 C95,190 100,150 120,120 Z');
    svg.append(outline);
    for (const point of points) {
      const [x, y] = project(point.lat, point.lng, width, height);
      const g = document.createElementNS('http://www.w3.org/2000/svg', 'g');
      g.setAttribute('class', 'media-map-pin' + (selected === point.id ? ' is-selected' : ''));
      g.style.cursor = 'pointer';
      const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      circle.setAttribute('cx', String(x));
      circle.setAttribute('cy', String(y));
      circle.setAttribute('r', String(Math.min(18, 7 + Math.sqrt(point.count))));
      circle.setAttribute('class', 'media-map-dot');
      const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      label.setAttribute('x', String(x));
      label.setAttribute('y', String(y - 14));
      label.setAttribute('text-anchor', 'middle');
      label.setAttribute('class', 'media-map-label');
      label.textContent = `${point.label} · ${point.count}`;
      g.append(circle, label);
      g.addEventListener('click', () => {
        selected = point.id;
        renderStage();
        renderList();
      });
      svg.append(g);
    }
    stage.append(svg);
  }

  function renderList() {
    list.replaceChildren();
    const rows = selected ? points.filter((p) => p.id === selected) : points;
    if (!rows.length) {
      list.append(el('p', 'media-map-empty', 'Немає подій для відображення. Регіональні фільтри також доступні у стрічці.'));
      return;
    }
    for (const point of rows) {
      const card = el('article', 'media-map-card');
      card.append(el('strong', '', point.label), el('span', 'media-map-count', String(point.count)));
      const ul = el('ul', 'media-map-posts');
      for (const post of point.posts.slice(0, 8)) {
        const li = el('li');
        const a = el('a', '', (post.title || post.text || post.id || 'Публікація').slice(0, 120));
        if (post.url) {
          a.href = post.url;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
        } else {
          a.href = '#/';
        }
        li.append(a, el('small', '', [post.platform, post.origin, post.publishedAt || post.published_at].filter(Boolean).join(' · ')));
        ul.append(li);
      }
      card.append(ul);
      list.append(card);
    }
  }

  return {
    mount(target) {
      root = el('section', 'media-map');
      const toolbar = el('div', 'media-map-toolbar');
      for (const cat of CATEGORIES) {
        const b = el('button', '', cat.label);
        b.type = 'button';
        b.dataset.scope = cat.id;
        b.setAttribute('aria-pressed', String(scope === cat.id));
        b.onclick = () => {
          scope = cat.id;
          selected = null;
          for (const btn of toolbar.querySelectorAll('button')) btn.setAttribute('aria-pressed', String(btn.dataset.scope === scope));
          load();
        };
        toolbar.append(b);
      }
      summary = el('p', 'media-map-summary');
      stage = el('div', 'media-map-stage');
      list = el('div', 'media-map-list');
      const body = el('div', 'media-map-body');
      body.append(stage, list);
      root.append(toolbar, summary, body, el('p', 'media-map-note', 'Медіакарта ARGUS показує лише публікації архіву за регіонами. Це не система відстеження військових цілей.'));
      target.replaceChildren(root);
      load();
    },
    refresh() { if (root?.isConnected) load(); },
    clear() { root = stage = list = summary = null; points = []; selected = null; },
  };
}
