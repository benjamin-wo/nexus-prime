import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Tests run in the en-US locale wherever they run. The app formats dates and numbers in the
// device's locale, and the tests expect en-US output (as on CI), so on a Mac set to another
// locale (en-SG writes "20 Nov 2026", not "Nov 20, 2026") they would fail. The test workers
// are child processes, so they pick this up when they start.
if (process.env.VITEST) process.env.LC_ALL = "en_US.UTF-8";

// `vite build --mode lab` builds the block lab (lab.html, ADR 0009 and plan step 1.3) on its own, into dist-lab. It
// is not an input of the production build, so the lab never ships; src/spaces/lab/lab-isolation.test.ts holds that.
// In development `/lab.html` is served by `vite` like any page.
const LAB_MODE = "lab";

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  // The lab needs none of the app's public files (icons, manifest, sitemap).
  ...(mode === LAB_MODE ? { publicDir: false as const } : {}),
  build: {
    ...(mode === LAB_MODE ? { outDir: "dist-lab", emptyOutDir: true } : {}),
    // Fonts must stay files: the CSP (font-src 'self') blocks data: URIs.
    assetsInlineLimit: (file) => (/\.woff2?$/.test(file) ? false : undefined),
    rollupOptions: {
      // Two entries: the app, and the public pages (landing, privacy, terms, support), which are
      // plain prerendered HTML that the server serves at / (for visitors), /privacy, /terms and /support.
      input: (mode === LAB_MODE ? { lab: resolve(__dirname, "lab.html") } : {
        index: resolve(__dirname, "index.html"),
        landing: resolve(__dirname, "landing/index.html"),
        privacy: resolve(__dirname, "landing/privacy.html"),
        terms: resolve(__dirname, "landing/terms.html"),
        support: resolve(__dirname, "landing/support.html"),
      }) as Record<string, string>,
      output: {
        // The libraries every page shares change far less often than the app, so keep them in
        // their own file: a deploy then leaves the browser's cached copy of it alone.
        manualChunks: (id) =>
          /node_modules\/(react|react-dom|react-router|react-router-dom|scheduler|@tanstack)\//.test(id) ? "vendor" : undefined,
      },
    },
  },
  server: { proxy: { "/api": { target: "http://localhost:8000", ws: true }, "/healthz": "http://localhost:8000" } },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
}));
