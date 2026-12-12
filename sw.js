// Workspace bundle: assets/4c1cf9eaa9d2b243e517d64d/
const SHELL = 'argus-shell-v2';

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
  if (event.data === 'argus-check-push-version') event.ports?.[0]?.postMessage({argusPushVersion:1});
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
    event.respondWith(fetch(request, {cache: 'no-cache'}).then(response => {
      if (response.ok) {
        const copy = response.clone();
        event.waitUntil(caches.open(SHELL).then(cache => cache.put(request, copy)).catch(() => {}));
      }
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

// The sender only passes an opaque id and language. Never render publisher
// text, account data, or a third-party URL on an unattended lock screen.
const isPushPostId=id=>typeof id==='string'&&/^(?:[a-f0-9]{64}|[a-z][a-z0-9_-]{0,23}:[A-Za-z0-9_-][A-Za-z0-9_./:-]{0,159})$/.test(id);
self.addEventListener('push', event => {
  let payload;
  try {payload=event.data?.json();} catch {/* Safari requires a visible notification even for a malformed push. */}
  const id=payload?.version===1&&payload?.type==='verified_post'&&
    isPushPostId(payload.id)?payload.id:null;
  const en=payload?.language==='en';
  event.waitUntil(self.registration.showNotification('ARGUS', {
    body:id?(en?'New publication in ARGUS.':'Нова публікація в ARGUS.'):
      (en?'You received an ARGUS notification.':'Надійшло сповіщення ARGUS.'),
    icon:new URL('./pwa-icon-192.png',self.registration.scope).href,
    tag:id?'argus-post-'+id:'argus-post-notice',
    renotify:false,
    data:{argusPush:true,id},
  }));
});
self.addEventListener('notificationclick', event => {
  if(event.notification.data?.argusPush!==true)return;
  event.notification.close();
  event.waitUntil((async()=>{
    const target=new URL('./#/feed',self.registration.scope);
    const id=event.notification.data.id;
    if(isPushPostId(id)) target.hash='/feed?notice='+encodeURIComponent(id);
    const clients=await self.clients.matchAll({type:'window',includeUncontrolled:true});
    const open=clients.find(client=>{
      const url=new URL(client.url);
      return url.origin===target.origin&&url.pathname===target.pathname;
    });
    if(open){
      if(open.url===target.href || !isPushPostId(id)){await open.focus();return;}
      try {const client=await open.navigate(target.href);if(client){await client.focus();return;}} catch {/* Fall back to an ARGUS window. */}
    }
    await self.clients.openWindow(target.href);
  })());
});
