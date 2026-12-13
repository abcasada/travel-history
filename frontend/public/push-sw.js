/*
 * Web Push in the app's service worker (auth.md §7.5, work-order item 37). The generated
 * worker (/app/sw.js, Workbox) imports this file (vite.config.ts `workbox.importScripts`); it
 * adds no caching (D-130: the worker precaches the shell only).
 *
 * A push carries {title, body, path, tag} (backend travel/accounts/webpush.py): no personal
 * data, the page fetches the details after sign-in. Android and desktop show a "Review" action;
 * iOS (16.4+, home-screen app only) has no action buttons, and tapping the notification opens
 * the same page. Only paths inside the app (/app/...) on this origin are ever opened.
 */
const APP = "/app/";

// Normalise first, then check: "/app/../x" starts with /app/ but opens /x (delta review M-10).
function appPath(path) {
  if (typeof path !== "string" || !path.startsWith(APP)) return APP;
  let url;
  try {
    url = new URL(path, self.location.origin);
  } catch {
    return APP;
  }
  if (url.origin !== self.location.origin || !url.pathname.startsWith(APP)) return APP;
  return url.pathname + url.search;
}

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch {
    data = {};
  }
  const path = appPath(data.path);
  const options = {
    body: typeof data.body === "string" ? data.body : "",
    icon: `${APP}icons/icon-192.png`,
    badge: `${APP}icons/favicon-64.png`,
    data: { path },
  };
  if (typeof data.tag === "string" && data.tag) options.tag = data.tag;
  if (path !== APP) options.actions = [{ action: "review", title: "Review" }];
  const title = typeof data.title === "string" && data.title ? data.title : "Travel History";
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL(appPath(event.notification.data?.path), self.location.origin).href;
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of windows) {
        if (new URL(client.url).origin !== self.location.origin) continue;
        const focused = await client.focus();
        if (focused && "navigate" in focused) {
          try {
            await focused.navigate(url);
            return;
          } catch {
            // An uncontrolled window can't be navigated from here: open a new one instead.
          }
        }
        break;
      }
      await self.clients.openWindow(url);
    })(),
  );
});
