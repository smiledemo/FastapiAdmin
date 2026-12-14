// Only the offline scanner's HTML and explicitly linked static assets enter Cache Storage.
const root = new URL(self.registration.scope);
const shell = new URL("index.html", root);
const app = new URL("../", root);
const prefix = "hospital-scan-shell:" + root.pathname + ":";
const name = prefix + (new URL(self.location.href).searchParams.get("release") || "dev");

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const response = await fetch(shell, { cache: "reload", credentials: "omit" });
    if (!response.ok || response.redirected) throw new Error("Offline scanner shell unavailable");
    const text = await response.clone().text();
    if (!text.includes("医院档案离线扫描")) throw new Error("Unexpected offline scanner shell");
    const assets = new Set();
    for (const tag of text.matchAll(/<(?:script|link)\b[^>]*>/gi)) {
      const match = tag[0].match(/(?:src|href)="([^"]+)"/);
      if (!match) continue;
      const url = new URL(match[1], shell);
      const relative = url.pathname.slice(app.pathname.length);
      if (url.origin === app.origin && url.pathname.startsWith(app.pathname)
        && !url.search && /^(?:assets|js|css)\/[-\w.@\/]+\.(?:js|css)$/.test(relative)) {
        assets.add(url.href);
      }
    }
    if (!assets.size) throw new Error("Offline scanner must be built before caching");
    const cache = await caches.open(name);
    try {
      await cache.addAll([...assets].map((url) => new Request(url, { credentials: "omit", cache: "reload" })));
      await cache.put(shell, response);
    } catch (error) {
      await caches.delete(name);
      throw error;
    }
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith(prefix) && key !== name) await caches.delete(key);
    }
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== app.origin) return;
  if (request.mode === "navigate") {
    if (url.href === shell.href || url.href === root.href) {
      event.respondWith(caches.open(name).then(async (cache) => await cache.match(shell) || fetch(request)));
    }
    return;
  }
  if (!["script", "style"].includes(request.destination)) return;
  event.respondWith(caches.open(name).then(async (cache) => await cache.match(request) || fetch(request)));
});
