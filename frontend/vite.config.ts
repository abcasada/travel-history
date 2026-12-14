import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";
import { defineConfig } from "vitest/config";

// In dev the Vite server proxies API/auth calls to Django so the browser sees one origin
// (session cookie + CSRF work exactly as in production, where Django serves the built SPA).
const backend = process.env.VITE_BACKEND_URL ?? "http://web:8000";

export default defineConfig({
  base: "/app/",
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      // A new version waits until the page takes it (src/platform/updates.ts, D-130): an
      // auto-updating worker would delete the old version's lazy chunks under a running page.
      registerType: "prompt",
      // main.tsx registers the worker itself (virtual:pwa-register) and only in builds.
      injectRegister: false,
      scope: "/app/",
      includeAssets: ["icons/apple-touch-icon.png", "icons/favicon-64.png"],
      manifest: {
        id: "/app/",
        name: "Travel History",
        short_name: "Travel",
        description: "Our family's travel history",
        lang: "en",
        start_url: "/app/",
        scope: "/app/",
        display: "standalone",
        orientation: "any",
        background_color: "#f8fafc",
        theme_color: "#1d4ed8",
        categories: ["travel"],
        icons: [
          { src: "icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
          { src: "icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
          { src: "icons/maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
        ],
      },
      workbox: {
        // The app shell only (D-130). No runtime caching at all: API responses (private,
        // per account) and map tiles always go to the network, so nothing one account saw can
        // be shown to the next after sign-out, and the 401s and the sign-in redirect reach the
        // page untouched. Source maps stay out of the precache.
        globPatterns: ["**/*.{js,css,html,png,svg,woff2,webmanifest}"],
        // Every navigation inside /app/ gets the shell; /api/ and /auth/ are outside the
        // worker's scope anyway, listed in case the scope ever widens.
        navigateFallback: "/app/index.html",
        navigateFallbackDenylist: [/^\/api\//, /^\/auth\//],
        runtimeCaching: [],
        cleanupOutdatedCaches: true,
        // Web Push (item 37): the push and notification-click handlers, public/push-sw.js
        // (served as /app/push-sw.js, outside the login wall like sw.js). No caching in it.
        importScripts: ["push-sw.js"],
      },
    }),
  ],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: backend },
      "/auth": { target: backend },
      "/healthz": { target: backend },
      // Public trip pages and their photos (item 38): Django's own pages, as in production.
      "^/(t|u|pm)/": { target: backend },
      // The self-hosted basemap's archives, glyphs and sprites (item 46c): same origin, ranges pass through.
      "/basemap": { target: backend },
    },
  },
  // MapLibre alone is ~800 kB minified; it is one cacheable chunk, not a sign of bloat.
  build: {
    outDir: "dist",
    sourcemap: true,
    chunkSizeWarningLimit: 1200,
    // A second entry: the public trip page's map (src/public/map.ts, item 39), which Django's
    // public pages load from the manifest (travel/public/assets.py), outside the SPA.
    manifest: true,
    rolldownOptions: { input: { main: "index.html", publicmap: "src/public/map.ts" } },
  },
  test: {
    environment: "jsdom",
    globals: true,
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.ts"],
    // 15 s, not Vitest's 5 s (item 43f, D-260): a few page tests do heavy jsdom work (the trip
    // list renders 200 rows twice, ~2.5 s alone) and ran past 5 s on a host busy with a
    // parallel lane. It only bounds a hung test (findBy/waitFor: 3 s, src/test/setup.ts).
    testTimeout: 15_000,
  },
});
