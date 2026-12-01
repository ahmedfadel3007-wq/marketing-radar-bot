// Service worker: يخلي التطبيق يفتح حتى من غير نت ويعرض آخر بيانات اتحملت
const CACHE = "radar-v9";
const SHELL = ["./", "index.html", "manifest.webmanifest", "icon-192.png", "icon-512.png", "apple-touch-icon.png", "favicon.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  // البيانات والصفحة: من النت الأول، ولو مفيش نت من الكاش
  if (url.pathname.endsWith("/data.json") || e.request.mode === "navigate") {
    const key = url.pathname.endsWith("/data.json") ? new Request("data.json") : e.request;
    e.respondWith(fetch(e.request.url, {cache: "no-cache", credentials: "same-origin"}).then(r => {
      if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(key, copy)); }
      return r;
    }).catch(() => caches.match(key).then(r => r || caches.match("index.html"))));
    return;
  }
  e.respondWith(caches.match(e.request).then(r => r || fetch(e.request)));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  const tab = (e.notification.data && e.notification.data.tab) || "home";
  e.waitUntil(self.clients.matchAll({ type: "window" }).then(list => {
    for (const c of list) { if ("focus" in c) { c.navigate("./#" + tab); return c.focus(); } }
    return self.clients.openWindow("./#" + tab);
  }));
});
