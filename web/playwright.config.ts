import { defineConfig, devices } from "@playwright/test";

// A locally installed Chromium can be used instead of Playwright's download.
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_PATH || undefined;

// The block lab (ADR 0009, plan step 1.3) is a separate build with its own server and its own project. It runs
// when the command line names it (`playwright test blocks`, `--project=lab`) or LAB_E2E=1, and the app's two
// projects then stay out of the way, so a run of either one never needs the other's build.
// The test workers load this file again with their own command line, so the choice is passed on in the environment.
if (/(^|\s)blocks(\s|$)|--project[= ]lab\b/.test(process.argv.join(" "))) process.env.LAB_E2E = "1";
const labRun = process.env.LAB_E2E === "1";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  reporter: process.env.CI ? "github" : "list",
  use: { baseURL: labRun ? "http://localhost:4174" : "http://localhost:4173", trace: "retain-on-failure", launchOptions: { executablePath } },
  webServer: labRun
    ? {
        // Build the lab afresh, then serve it from dist-lab (never dist).
        command: "npx vite build --mode lab && npx vite preview --outDir dist-lab --port 4174 --strictPort",
        url: "http://localhost:4174/lab.html",
        reuseExistingServer: false,
        timeout: 120_000,
      }
    : {
        command: "npx vite preview --port 4173 --strictPort",
        url: "http://localhost:4173",
        reuseExistingServer: !process.env.CI,
      },
  projects: labRun
    ? [{ name: "lab", testMatch: "blocks.spec.ts", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 800 } } }]
    : [
        { name: "desktop", testIgnore: "blocks.spec.ts", use: { ...devices["Desktop Chrome"] } },
        { name: "mobile", testIgnore: "blocks.spec.ts", use: { ...devices["Pixel 7"] } },
      ],
});
