/* Offline support.
 * Network-first with a short timeout, falling back to the cache: fresh programme
 * updates when online, instant offline use on bad conference Wi-Fi.
 */
const V = new URL(location.href).searchParams.get("v") || "dev";
const VERSION = `ioc26-${V}`;
const SHELL = ["./", "index.html", `styles.css?v=${V}`, `app.js?v=${V}`, "manifest.webmanifest", "icons/icon.svg", "icons/icon-192.png", "icons/icon-512.png", "../data/programme.json"];
const TIMEOUT_MS = 2500;

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  e.respondWith((async () => {
    const cache = await caches.open(VERSION);
    const network = fetch(e.request).then((res) => {
      if (res.ok) cache.put(e.request, res.clone());
      return res;
    });
    const timeout = new Promise((resolve) => setTimeout(resolve, TIMEOUT_MS));
    try {
      const res = await Promise.race([network, timeout]);
      if (res) return res;
    } catch (err) { /* offline */ }
    const cached = await cache.match(e.request, { ignoreSearch: true });
    if (cached) return cached;
    try { return await network; } catch (err) { return new Response("", { status: 504 }); }
  })());
});
