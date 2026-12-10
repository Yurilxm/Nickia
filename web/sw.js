/**
 * Nickia Service Worker v1.0
 * Cache estático para funcionamento offline + fallback de navegação
 */

const CACHE_NAME = 'nickia-v1';
const STATIC_ASSETS = [
  '/',
  '/static/css/style.css',
  '/static/js/main.js',
  '/static/js/api.js',
  '/static/js/audio.js',
  '/static/js/video.js',
  '/static/js/history.js',
  '/static/js/pronunciation.js',
  '/static/js/ui.js',
  '/static/js/modal.js',
  '/manifest.json',
  'https://cdn.jsdelivr.net/npm/remixicon@4.5.0/fonts/remixicon.css',
];

// Estratégia: Cache First para assets estáticos, Network First para HTML/API
async function installHandler(event) {
  const cache = await caches.open(CACHE_NAME);
  await cache.addAll(STATIC_ASSETS.map(url => new Request(url, { credentials: 'same-origin' })));
  console.log('[SW] Instalado e assets em cache');
  self.skipWaiting();
}

async function activateHandler(event) {
  // Limpa caches antigos
  const keys = await caches.keys();
  await Promise.all(
    keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k))
  );
  console.log('[SW] Ativado, caches antigos limpos');
  self.clients.claim();
}

async function fetchHandler(event) {
  const { request } = event;
  const url = new URL(request.url);

  // Ignora requests não-GET e cross-origin (CDN do remixicon)
  if (request.method !== 'GET' || url.origin !== location.origin) {
    // Para CDN, usa Network Only
    if (url.origin !== location.origin) {
      return fetch(request);
    }
    return;
  }

  // API e jobs: Network First (sempre tenta rede, fallback cache se offline)
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/jobs/') ||
      url.pathname.startsWith('/generate') || url.pathname.startsWith('/video/') ||
      url.pathname.startsWith('/voices/') || url.pathname.startsWith('/outputs/') ||
      url.pathname.startsWith('/pronunciation') || url.pathname.startsWith('/health')) {
    event.respondWith(networkFirst(request));
    return;
  }

  // HTML principal: Network First com fallback offline
  if (request.headers.get('accept')?.includes('text/html') || url.pathname === '/') {
    event.respondWith(networkFirst(request));
    return;
  }

  // Assets estáticos (CSS, JS, manifest, icons): Cache First
  event.respondWith(cacheFirst(request));
}

async function cacheFirst(request) {
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(request);
  if (cached) return cached;

  try {
    const response = await fetch(request);
    if (response.ok) cache.put(request, response.clone());
    return response;
  } catch (e) {
    console.warn('[SW] Falha ao buscar', request.url, e);
    // Fallback para página offline se for navegação
    if (request.headers.get('accept')?.includes('text/html')) {
      return caches.match('/');
    }
    throw e;
  }
}

async function networkFirst(request) {
  const cache = await caches.open(CACHE_NAME);
  try {
    const response = await fetch(request);
    if (response.ok) cache.put(request, response.clone());
    return response;
  } catch (e) {
    console.log('[SW] Offline, tentando cache para', request.url);
    const cached = await cache.match(request);
    if (cached) return cached;
    // Fallback final para navegação
    if (request.headers.get('accept')?.includes('text/html')) {
      return caches.match('/');
    }
    throw e;
  }
}

// Listeners
self.addEventListener('install', installHandler);
self.addEventListener('activate', activateHandler);
self.addEventListener('fetch', fetchHandler);

// Mensagens do cliente (ex.: skipWaiting)
self.addEventListener('message', event => {
  if (event.data === 'skipWaiting') self.skipWaiting();
});

console.log('[SW] Service Worker carregado');