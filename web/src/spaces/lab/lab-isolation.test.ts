// @vitest-environment node
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import config from "../../../vite.config";

/**
 * The block lab must never ship (plan step 1.3): it is its own build into dist-lab, and nothing the production
 * build reaches may point at it. These tests read the build configuration, every file that could pull the lab in,
 * and, when a production build is on disk, its output.
 */

const WEB = join(dirname(fileURLToPath(import.meta.url)), "../../..");
const LAB_DIR = join(WEB, "src/spaces/lab");

type Resolved = { build?: { outDir?: string; emptyOutDir?: boolean; rollupOptions?: { input?: Record<string, string> } } };
const resolveConfig = async (mode: string): Promise<Resolved> =>
  (typeof config === "function" ? await config({ mode, command: "build", isSsrBuild: false, isPreview: false }) : config) as Resolved;

function files(dir: string, skip: (path: string) => boolean = () => false): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const path = join(dir, e.name);
    if (skip(path)) return [];
    return e.isDirectory() ? files(path, skip) : [path];
  });
}

describe("the block lab stays out of the production build", () => {
  it("is built by `--mode lab` alone, from lab.html, into dist-lab", async () => {
    const lab = await resolveConfig("lab");
    expect(Object.keys(lab.build?.rollupOptions?.input ?? {})).toEqual(["lab"]);
    expect(lab.build?.rollupOptions?.input?.lab).toMatch(/lab\.html$/);
    expect(lab.build?.outDir).toBe("dist-lab");
  });

  it("does not list the lab among the production build's inputs, and does not write to dist-lab", async () => {
    for (const mode of ["production", "development"]) {
      const prod = await resolveConfig(mode);
      const inputs = Object.entries(prod.build?.rollupOptions?.input ?? {});
      expect(inputs.length).toBeGreaterThan(0);
      for (const [name, path] of inputs) {
        expect(name).not.toBe("lab");
        expect(path).not.toMatch(/lab/);
      }
      expect(prod.build?.outDir ?? "dist").not.toBe("dist-lab");
    }
  });

  it("is reached by no page and no module outside its own folder", () => {
    const pages = ["index.html", ...files(join(WEB, "landing")).map((f) => relative(WEB, f))];
    for (const page of pages) expect(readFileSync(join(WEB, page), "utf8"), page).not.toMatch(/lab\.html|spaces\/lab/);
    const own = (path: string) => path.startsWith(LAB_DIR);
    for (const file of files(join(WEB, "src"), (p) => p.startsWith(LAB_DIR))) {
      if (own(file) || !/\.(tsx?|css)$/.test(file) || /\.test\.tsx?$/.test(file)) continue;
      expect(readFileSync(file, "utf8"), relative(WEB, file)).not.toMatch(/spaces\/lab|\.\/lab\/|lab\.html/);
    }
  });

  it("keeps the lab out of dist, when a production build is there", () => {
    const dist = join(WEB, "dist");
    if (!existsSync(dist)) return; // `npm run build` has not been run here; CI checks the output after building
    expect(existsSync(join(dist, "lab.html"))).toBe(false);
    for (const file of files(dist)) {
      if (!/\.(html|js|css)$/.test(file)) continue;
      expect(readFileSync(file, "utf8"), relative(WEB, file)).not.toMatch(/data-lab-example|data-lab-ready|Block lab/);
    }
  });
});
