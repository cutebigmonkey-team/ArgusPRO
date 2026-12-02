const SHELL = 'argus-shell-v1';
const STATIC = 'argus-static-v1';

self.addEventListener('install', () => { self.skipWaiting(); });
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(key => key !== SHELL && key !== STATIC).map(key => caches.delete(key)));
    await self.clients.claim();
  })());
});

function cacheable(request, url) {
  if (request.method !== 'GET' || url.origin !== self.location.origin) return false;
  if (url.pathname.endsWith('/config.js') || url.pathname.endsWith('/release.json')) return false;
  if (url.pathname.endsWith('/sw.js')) return false;
  return true;
}

async function networkFirst(request) {
  const cache = await caches.open(SHELL);
  try {
    const fresh = await fetch(request);
    if (fresh.ok) await cache.put(request, fresh.clone());
    return fresh;
  } catch {
    return (await cache.match(request)) || (await cache.match('/index.html')) || Response.error();
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(STATIC);
  const hit = await cache.match(request);
  if (hit) return hit;
  const fresh = await fetch(request);
  if (fresh.ok) await cache.put(request, fresh.clone());
  return fresh;
}

self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (!cacheable(event.request, url)) return;
  if (event.request.mode === 'navigate' || url.pathname === '/' || url.pathname.endsWith('.html')) {
    event.respondWith(networkFirst(event.request));
    return;
  }
  if (url.pathname.includes('/assets/') || /\.(?:css|mjs|js|wasm|svg|png|webmanifest)$/.test(url.pathname)) {
    event.respondWith(cacheFirst(event.request));
  }
});

self.addEventListener('message', event => {
  if (event.data === 'purge-private') {
    event.waitUntil(Promise.resolve());
  }
  if (event.data === 'skip-waiting') self.skipWaiting();
});
