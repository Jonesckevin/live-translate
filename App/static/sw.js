/* Live Translate - Service Worker
 *
 * Strategy:
 *  - Precache the app shell (HTML + static assets) so the UI loads instantly
 *    and works as an installed app.
 *  - Navigations (HTML) are network-first with an offline fallback to the
 *    cached shell, so users always get the latest UI when online.
 *  - Static assets are cache-first (stale-while-revalidate) for speed.
 *  - API / Socket.IO requests are NEVER cached: they are server-backed and
 *    require authentication, so caching them could leak data across users.
 */

// Substituted with the app's ASSET_VERSION when served from /sw.js (app.py).
// Bumping ASSET_VERSION changes CACHE_NAME, which is what forces browsers to
// refetch static assets that would otherwise be served cache-first.
// Keep the `v` prefix: this becomes `live-translate-v<version>`.
const VERSION = 'v__ASSET_VERSION__';
const CACHE_NAME = `live-translate-${VERSION}`;

// Core app shell. Keep in sync with templates/index.html script/style refs.
const PRECACHE_URLS = [
  '/',
  '/static/style.css?v=__ASSET_VERSION__',
  '/static/icons.js?v=__ASSET_VERSION__',
  '/static/i18n-data.js?v=__ASSET_VERSION__',
  '/static/i18n.js?v=__ASSET_VERSION__',
  '/static/phonetics-kanji.js?v=__ASSET_VERSION__',
  '/static/phonetics.js?v=__ASSET_VERSION__',
  '/static/pwa.js?v=__ASSET_VERSION__',
  '/static/app.js?v=__ASSET_VERSION__',
  '/static/socket.io.min.js?v=__ASSET_VERSION__',
  '/static/api-manager.js?v=__ASSET_VERSION__',
  '/static/auth-widget.js?v=__ASSET_VERSION__',
  '/static/keyboard-manager.js?v=__ASSET_VERSION__',
  '/static/live-view.js?v=__ASSET_VERSION__',
  '/static/speech-manager.js?v=__ASSET_VERSION__',
  // The WebLLM and OPUS-MT wrappers are small and always loaded; their
  // vendored runtimes under /static/vendor/ are cached on first use instead,
  // so users who never choose an in-browser engine do not pay for them.
  '/static/webllm.js?v=__ASSET_VERSION__',
  '/static/opus-mt.js?v=__ASSET_VERSION__',
  '/static/opus-mt-worker.js?v=__ASSET_VERSION__',
  '/static/manifest.json?v=__ASSET_VERSION__',
  '/static/icons/apple-touch-icon.png?v=__ASSET_VERSION__',
  '/static/icons/icon-192.png?v=__ASSET_VERSION__',
  '/static/icons/icon-512.png?v=__ASSET_VERSION__',
  '/static/icons/icon-maskable-512.png?v=__ASSET_VERSION__',
];

// Requests to these path prefixes must never be served from cache.
// /webllm-models/ holds locally hosted WebLLM weights: WebLLM caches them in
// its own Cache Storage, and intercepting them here would duplicate multi-GB
// shards in the app-shell cache.
const NETWORK_ONLY_PREFIXES = ['/api/', '/socket.io/', '/auth/', '/sw.js', '/webllm-models/'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_URLS))
  );
});

// The page's pwa.js shows an "Update app" action when a new worker is waiting
// and asks it to take over via this message, then reloads on controllerchange.
// Keeping the new worker waiting avoids reloading a conversation mid-session.
self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith('live-translate-') && key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;

  // Only handle GET requests.
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // Never cache authenticated/API traffic.
  if (NETWORK_ONLY_PREFIXES.some((p) => url.pathname.startsWith(p))) {
    return;
  }

  // Navigations: network-first, fall back to cached shell when offline.
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          const copy = response.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put('/', copy));
          return response;
        })
        .catch(() =>
          caches.match('/').then((cached) => cached || caches.match(request))
        )
    );
    return;
  }

  // Static assets: cache-first (stale-while-revalidate).
  event.respondWith(
    caches.match(request).then((cached) => {
      const network = fetch(request)
        .then((response) => {
          if (response && response.status === 200 && response.type === 'basic') {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
          }
          return response;
        })
        .catch(() => cached);
      return cached || network;
    })
  );
});
