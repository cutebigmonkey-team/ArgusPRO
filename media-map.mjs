/** ARGUS Media map — MapLibre clusters/heatmap over verified archive geo aggregates. */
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

function readJson(raw) {
  try {
    const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
    return parsed?.body || parsed || {};
  } catch {
    return {};
  }
}

function loadStyle(href) {
  if ([...document.styleSheets].some((s) => s.href && s.href.includes('maplibre-gl.css'))) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = href;
  document.head.append(link);
}

function loadScript(src) {
  return new Promise((resolve, reject) => {
    if (globalThis.maplibregl) return resolve(globalThis.maplibregl);
    const existing = document.querySelector('script[data-argus-maplibre]');
    if (existing) {
      existing.addEventListener('load', () => resolve(globalThis.maplibregl));
      existing.addEventListener('error', reject);
      return;
    }
    const script = document.createElement('script');
    script.src = src;
    script.async = true;
    script.dataset.argusMaplibre = '1';
    script.onload = () => resolve(globalThis.maplibregl);
    script.onerror = () => reject(new Error('MapLibre failed to load'));
    document.head.append(script);
  });
}

function basemap(theme) {
  // Public ArcGIS canvas tiles — no ARGUS API key embedded in the frontend.
  const layer = theme === 'light'
    ? 'Canvas/World_Light_Gray_Base'
    : 'Canvas/World_Dark_Gray_Base';
  return {
    version: 8,
    sources: {
      basemap: {
        type: 'raster',
        tiles: [`https://services.arcgisonline.com/ArcGIS/rest/services/${layer}/MapServer/tile/{z}/{y}/{x}`],
        tileSize: 256,
        attribution: 'Tiles © Esri · © OpenStreetMap contributors',
      },
    },
    layers: [{id: 'basemap', type: 'raster', source: 'basemap'}],
  };
}

export function createMediaMap({response, theme = 'dark'} = {}) {
  let root, map, maplibregl, mapNode, list, summary, filters, timeline, heat = true;
  let platform = '', category = '', keyword = '', from = '', to = '', day = '';
  let selectedRegion = '', refreshTimer = null, alive = false, currentTheme = theme;

  function api(path) {
    return readJson(typeof response === 'function' ? response(path) : {});
  }

  function query(base) {
    const u = new URL(base, 'https://argus.invalid');
    if (platform) u.searchParams.set('platform', platform);
    if (category) u.searchParams.set('category', category);
    if (keyword) u.searchParams.set('keyword', keyword);
    if (from) u.searchParams.set('from', from);
    if (to) u.searchParams.set('to', to);
    return u.pathname + u.search;
  }

  function toFeatureCollection(points) {
    return {
      type: 'FeatureCollection',
      features: (points || []).map((p) => ({
        type: 'Feature',
        properties: {
          id: p.id,
          label: p.label,
          count: p.count,
          confidence: p.confidence,
          level: p.level,
          aggregated: Boolean(p.aggregated),
        },
        geometry: {type: 'Point', coordinates: [p.lng, p.lat]},
      })),
    };
  }

  function ensureLayers() {
    if (!map.getSource('argus-media')) {
      map.addSource('argus-media', {
        type: 'geojson',
        data: toFeatureCollection([]),
        cluster: true,
        clusterMaxZoom: 11,
        clusterRadius: 52,
        clusterProperties: {sum: ['+', ['get', 'count']]},
      });
      map.addLayer({
        id: 'argus-heat',
        type: 'heatmap',
        source: 'argus-media',
        maxzoom: 9,
        paint: {
          'heatmap-weight': ['interpolate', ['linear'], ['get', 'count'], 1, 0.2, 40, 1],
          'heatmap-intensity': 0.85,
          'heatmap-radius': 28,
          'heatmap-opacity': heat ? 0.72 : 0,
          'heatmap-color': [
            'interpolate', ['linear'], ['heatmap-density'],
            0, 'rgba(0,0,0,0)',
            0.2, '#164e63',
            0.45, '#0f766e',
            0.7, '#f59e0b',
            1, '#ef4444',
          ],
        },
      });
      map.addLayer({
        id: 'argus-clusters',
        type: 'circle',
        source: 'argus-media',
        filter: ['has', 'point_count'],
        paint: {
          'circle-color': '#69dfbf',
          'circle-stroke-color': '#0d131d',
          'circle-stroke-width': 2,
          'circle-radius': ['step', ['get', 'point_count'], 16, 8, 20, 25, 26],
          'circle-opacity': 0.9,
        },
      });
      map.addLayer({
        id: 'argus-points',
        type: 'circle',
        source: 'argus-media',
        filter: ['!', ['has', 'point_count']],
        paint: {
          'circle-color': [
            'case',
            ['get', 'aggregated'], '#f4b580',
            ['>=', ['get', 'confidence'], 0.85], '#69dfbf',
            '#82baa9',
          ],
          'circle-radius': ['interpolate', ['linear'], ['get', 'count'], 1, 7, 30, 16],
          'circle-stroke-width': 2,
          'circle-stroke-color': '#0d131d',
          'circle-opacity': 0.95,
        },
      });
      map.on('click', 'argus-clusters', (e) => {
        const features = map.queryRenderedFeatures(e.point, {layers: ['argus-clusters']});
        const clusterId = features[0]?.properties?.cluster_id;
        const source = map.getSource('argus-media');
        source.getClusterExpansionZoom(clusterId, (err, zoom) => {
          if (err) return;
          map.easeTo({center: features[0].geometry.coordinates, zoom});
        });
      });
      map.on('click', 'argus-points', (e) => {
        const feature = e.features?.[0];
        if (!feature) return;
        selectedRegion = feature.properties.id;
        renderPosts();
        map.easeTo({center: feature.geometry.coordinates, zoom: Math.max(map.getZoom(), 6.5)});
      });
      for (const layer of ['argus-clusters', 'argus-points']) {
        map.on('mouseenter', layer, () => { map.getCanvas().style.cursor = 'pointer'; });
        map.on('mouseleave', layer, () => { map.getCanvas().style.cursor = ''; });
      }
    }
    map.setPaintProperty('argus-heat', 'heatmap-opacity', heat ? 0.72 : 0);
  }

  function renderPosts() {
    list.replaceChildren();
    if (!selectedRegion) {
      list.append(el('p', 'media-map-empty', 'Оберіть регіон на карті, щоб побачити публікації архіву.'));
      return;
    }
    const body = api(query(`/api/maps/geo/posts?region=${encodeURIComponent(selectedRegion)}&limit=40`));
    list.append(el('h3', '', selectedRegion));
    list.append(el('p', 'media-map-meta', `${body.total || 0} у вибірці · достовірність геоприв’язки з панелі карти`));
    const posts = body.posts || [];
    if (!posts.length) {
      list.append(el('p', 'media-map-empty', 'Немає публікацій для цього регіону за поточними фільтрами.'));
      return;
    }
    for (const post of posts) {
      const card = el('article', 'media-map-card media-map-card--animate');
      const title = el('a', 'media-map-link', post.title || post.id);
      if (post.url) {
        title.href = post.url;
        title.target = '_blank';
        title.rel = 'noopener noreferrer';
      } else title.href = '#/';
      card.append(title);
      card.append(el('small', '', [post.platform, post.origin, post.publishedAt, post.sourceName].filter(Boolean).join(' · ')));
      list.append(card);
    }
  }

  function renderTimeline(days) {
    timeline.replaceChildren();
    if (!days?.length) {
      timeline.append(el('span', 'media-map-muted', 'Немає датованих публікацій у вибірці'));
      return;
    }
    const max = Math.max(1, ...days.map((d) => d.count));
    const scrub = el('div', 'media-map-timeline-track');
    for (const item of days.slice(-42)) {
      const bar = button('', () => {
        day = day === item.date ? '' : item.date;
        from = day; to = day;
        const fromInput = filters.querySelector('[data-from]');
        const toInput = filters.querySelector('[data-to]');
        if (fromInput) fromInput.value = from;
        if (toInput) toInput.value = to;
        refresh();
      }, 'media-map-day');
      bar.style.height = `${Math.max(18, Math.round((item.count / max) * 46))}px`;
      bar.title = `${item.date}: ${item.count}`;
      bar.setAttribute('aria-pressed', String(day === item.date));
      scrub.append(bar);
    }
    timeline.append(scrub);
  }

  function refresh() {
    if (!alive) return;
    const body = api(query('/api/maps/geo?limit=250'));
    const points = body.points || [];
    summary.textContent = [
      `${body.located || 0} із геоприв’язкою`,
      `${body.unlocated || 0} без місця`,
      `${body.totalMatched || 0} у фільтрі`,
    ].join(' · ');
    if (map?.getSource('argus-media')) {
      map.getSource('argus-media').setData(toFeatureCollection(points));
    }
    renderTimeline(body.days || []);
    if (selectedRegion) renderPosts();
    const chips = filters.querySelector('[data-platforms]');
    if (chips && body.platforms) {
      chips.replaceChildren();
      chips.append(platformChip('', 'Усі'));
      for (const row of body.platforms.slice(0, 10)) chips.append(platformChip(row.id, `${row.id} (${row.count})`));
    }
  }

  function platformChip(id, label) {
    const b = button(label, () => { platform = id; refresh(); }, 'media-map-chip');
    b.setAttribute('aria-pressed', String(platform === id));
    return b;
  }

  function buildFilters() {
    filters = el('div', 'media-map-filters');
    const search = el('input', 'media-map-search');
    search.type = 'search';
    search.placeholder = 'Ключове слово';
    search.setAttribute('aria-label', 'Ключове слово');
    search.oninput = () => {
      keyword = search.value.trim();
      refresh();
    };
    const fromInput = el('input');
    fromInput.type = 'date';
    fromInput.dataset.from = '1';
    fromInput.setAttribute('aria-label', 'Від');
    fromInput.onchange = () => { from = fromInput.value; day = ''; refresh(); };
    const toInput = el('input');
    toInput.type = 'date';
    toInput.dataset.to = '1';
    toInput.setAttribute('aria-label', 'До');
    toInput.onchange = () => { to = toInput.value; day = ''; refresh(); };
    const heatBtn = button('Теплова карта', () => {
      heat = !heat;
      heatBtn.setAttribute('aria-pressed', String(heat));
      if (map?.getLayer('argus-heat')) map.setPaintProperty('argus-heat', 'heatmap-opacity', heat ? 0.72 : 0);
    });
    heatBtn.setAttribute('aria-pressed', 'true');
    const platforms = el('div', 'media-map-chips');
    platforms.dataset.platforms = '1';
    filters.append(search, fromInput, toInput, heatBtn, platforms);
  }

  return {
    async mount(target, {theme} = {}) {
      alive = true;
      currentTheme = theme || currentTheme;
      root = el('section', 'media-map');
      const floating = el('div', 'media-map-floating');
      summary = el('p', 'media-map-summary', 'Завантаження медіакарти…');
      buildFilters();
      floating.append(summary, filters);
      mapNode = el('div', 'media-map-canvas');
      list = el('aside', 'media-map-list');
      timeline = el('div', 'media-map-timeline');
      const stage = el('div', 'media-map-stage');
      stage.append(mapNode, floating, timeline);
      const body = el('div', 'media-map-body');
      body.append(stage, list);
      root.append(body, el('p', 'media-map-note',
        'Медіакарта ARGUS показує агреговану медійну активність архіву. Чутливі воєнні згадки зводяться до рівня області. Це не оперативний військовий трекер.'));
      target.replaceChildren(root);
      list.append(el('p', 'media-map-empty', 'Оберіть регіон на карті.'));

      try {
        loadStyle(new URL('./maplibre-gl.css', import.meta.url).href);
        maplibregl = await loadScript(new URL('./maplibre-gl.js', import.meta.url).href);
        if (!alive) return;
        map = new maplibregl.Map({
          container: mapNode,
          style: basemap(currentTheme),
          center: [31.2, 48.5],
          zoom: 5.2,
          attributionControl: true,
          maxZoom: 12,
        });
        map.addControl(new maplibregl.NavigationControl({showCompass: false}), 'top-right');
        map.on('load', () => {
          ensureLayers();
          refresh();
          requestAnimationFrame(() => map.resize());
          setTimeout(() => map?.resize(), 250);
        });
        new ResizeObserver(() => map?.resize()).observe(mapNode);
      } catch (error) {
        summary.textContent = 'Не вдалося ініціалізувати MapLibre: ' + error.message;
        const body = api(query('/api/maps/geo?limit=250'));
        summary.textContent += ` · доступно ${body.located || 0} геоприв’язок у архіві`;
      }
      refreshTimer = setInterval(() => { if (!document.hidden) refresh(); }, 45000);
    },
    setTheme(theme) {
      currentTheme = theme === 'light' ? 'light' : 'dark';
      if (!map || !maplibregl) return;
      const data = map.getSource('argus-media')?._data;
      map.setStyle(basemap(currentTheme));
      map.once('style.load', () => {
        ensureLayers();
        if (data) map.getSource('argus-media').setData(data);
        else refresh();
      });
    },
    refresh() { refresh(); },
    clear() {
      alive = false;
      clearInterval(refreshTimer);
      refreshTimer = null;
      map?.remove();
      map = null;
      root = mapNode = list = summary = filters = timeline = null;
      selectedRegion = '';
    },
  };
}
