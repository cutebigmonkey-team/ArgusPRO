const SHELL = 'argus-shell-v1';

self.addEventListener('install', () => {
  // Wait for the open page to accept the new version.
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(
    keys.filter(key => key.startsWith('argus-') && key !== SHELL).map(key => caches.delete(key)),
  )).then(() => self.clients.claim()));
});

self.addEventListener('message', event => {
  if (event.data === 'skip-waiting') self.skipWaiting();
});

function sameOrigin(url) {
  return url.origin === self.location.origin;
}

function isNavigation(request, url) {
  return request.mode === 'navigate' || url.pathname.endsWith('.html') || url.pathname === '/' || url.pathname.endsWith('/');
}

function isStatic(url) {
  return url.pathname.includes('/assets/') || /\.(?:css|js|mjs|wasm|svg|png|webmanifest|json|txt)$/.test(url.pathname);
}

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (!sameOrigin(url)) return;
  if (url.pathname.startsWith('/api/') || request.headers.has('authorization')) return;

  if (isNavigation(request, url)) {
    event.respondWith(fetch(request).then(response => {
      const copy = response.clone();
      caches.open(SHELL).then(cache => cache.put(request, copy)).catch(() => {});
      return response;
    }).catch(() => caches.match(request).then(hit => hit || caches.match('./'))));
    return;
  }

  if (!isStatic(url)) return;
  event.respondWith(caches.match(request).then(hit => hit || fetch(request).then(response => {
    if (response.ok) {
      const copy = response.clone();
      caches.open(SHELL).then(cache => cache.put(request, copy)).catch(() => {});
    }
    return response;
  })));
});
