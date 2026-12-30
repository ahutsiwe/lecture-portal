'use strict';
// Сервис-воркер: страница открывается и без сети (показывает оболочку и понятное сообщение).
// Личные данные не кэшируются: запросы к /api/, /files/ и /download/ всегда идут напрямую на сервер.
const CACHE = 'lectures-shell-v10';
const SHELL = ['/', '/app.js', '/style.css', '/manifest.webmanifest', '/icon.svg?v=2', '/subjects.svg', '/scenes.svg', '/icon-192.png?v=2', '/icon-512.png?v=2', '/apple-touch-icon.png?v=2'];
const SLOW_MS = 4000; // если сеть отвечает дольше — показываем сохранённую копию, а свежую подгружаем в фоне

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim()));
});

function fromCache(req) {
  return caches.match(req, { ignoreSearch: true })
    .then(hit => hit || (req.mode === 'navigate' ? caches.match('/') : undefined));
}

function networkFirst(req) {
  return new Promise(resolve => {
    let answered = false;
    const answer = res => { if (!answered && res) { answered = true; resolve(res); } };
    const timer = setTimeout(() => { fromCache(req).then(answer); }, SLOW_MS);
    fetch(req).then(res => {
      clearTimeout(timer);
      if (res.ok && res.type === 'basic') {
        const copy = res.clone();
        caches.open(CACHE).then(c => c.put(req, copy)).catch(() => {});
      }
      answer(res);
    }).catch(() => {
      clearTimeout(timer);
      fromCache(req).then(hit => {
        if (hit) answer(hit);
        else if (!answered) { answered = true; resolve(Response.error()); }
      });
    });
  });
}

self.addEventListener('fetch', e => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/files/') || url.pathname.startsWith('/download/')) return;
  if (req.headers.has('range')) return;
  e.respondWith(networkFirst(req));
});
