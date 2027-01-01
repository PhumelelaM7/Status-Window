/* Status Window service worker. Served from /sw.js so its scope is the whole site.
 *
 * Caches only: the app shell (CSS, icons) and the offline page.
 * Page loads go to the network first; if that fails, the offline page is shown.
 * Logged-in pages, form posts and any other request are never stored.
 */
const CACHE_NAME = "{{ cache_name }}";
const CACHE_PREFIX = "{{ cache_prefix }}";
const SHELL = {{ shell_urls|safe }};
const OFFLINE_URL = "{{ offline_url }}";
const STATIC_PREFIX = "{{ static_prefix }}";

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(SHELL.map((url) => new Request(url, { cache: "reload" }))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((names) => Promise.all(
        names
          .filter((name) => name.startsWith(CACHE_PREFIX) && name !== CACHE_NAME)
          .map((name) => caches.delete(name))
      ))
      .then(() => self.clients.claim())
  );
});

function isHtmlResponse(response) {
  const type = (response && response.headers && response.headers.get("content-type")) || "";
  return type.indexOf("text/html") !== -1;
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") {
    return; // never touch POSTs (logins, signup, quest actions)
  }
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) {
    return;
  }

  // Page loads: network first, never stored. HTML with forms must stay fresh
  // so the CSRF cookie and token stay in step. Offline page if the network fails.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request, { cache: "no-store" }).catch(() => caches.match(OFFLINE_URL))
    );
    return;
  }

  // Static files: cache first, fill the cache on the first request.
  // Never store HTML, even if a form page is requested as a subresource.
  if (url.pathname.startsWith(STATIC_PREFIX)) {
    event.respondWith(
      caches.match(request).then((cached) => {
        if (cached) {
          return cached;
        }
        return fetch(request).then((response) => {
          if (response.ok && !isHtmlResponse(response)) {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
          }
          return response;
        });
      })
    );
    return;
  }
  // Everything else (JSON endpoints, HTML fragments) goes straight to the network.
});
