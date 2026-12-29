import type { ComponentType } from "react";

import { BLOCK_NAMES, type BlockName, type BlockProps } from "../types";

/**
 * What the block lab can draw: every `blocks/<name>.examples.ts`, joined to the component beside it, found by
 * `import.meta.glob`, so a block another worker adds shows up here with no change to the lab.
 *
 * An examples file is `blocks/<name>.examples.ts` and exports `examples: {name, heading, data}[]`; the component
 * is `blocks/<Name>.tsx` and exports `<Name>` (named, so `list` is `List`). A block with one but not the other is
 * still listed, with a `problem` that the lab draws and the checks fail on, so a half-built block cannot hide.
 */

export type Example = { name: string; heading: string; data: unknown };
// The component takes the data of its own block; the lab hands it whatever the examples file says.
export type LabComponent = ComponentType<BlockProps<any>>; // eslint-disable-line @typescript-eslint/no-explicit-any

export type LabBlock = {
  name: BlockName;
  examples: Example[];
  Component: LabComponent | null;
  /** Why the block cannot be drawn, or null. */
  problem: string | null;
};

type ExamplesModule = { examples?: unknown };

const exampleFiles = import.meta.glob<ExamplesModule>("../blocks/*.examples.ts", { eager: true });
const componentFiles = import.meta.glob<Record<string, unknown>>(["../blocks/*.tsx", "!../blocks/*.test.tsx"], { eager: true });

const base = (path: string) => path.replace(/^.*\//, "");
const capital = (name: string) => name.charAt(0).toUpperCase() + name.slice(1);

function asExamples(value: unknown): Example[] | null {
  if (!Array.isArray(value)) return null;
  const ok = value.every(
    (e) => e && typeof e === "object" && typeof (e as Example).name === "string" && typeof (e as Example).heading === "string" && "data" in e,
  );
  return ok ? (value as Example[]) : null;
}

/** Find the blocks from the two file lists (a function of its input so a test can try odd ones). */
export function discover(examplePaths: Record<string, ExamplesModule>, componentPaths: Record<string, Record<string, unknown>>): LabBlock[] {
  const names = new Set<string>();
  for (const path of Object.keys(examplePaths)) names.add(base(path).replace(/\.examples\.ts$/, "").toLowerCase());
  for (const path of Object.keys(componentPaths)) names.add(base(path).replace(/\.tsx$/, "").toLowerCase());

  const blocks: LabBlock[] = [];
  for (const raw of [...names].sort()) {
    const known = (BLOCK_NAMES as readonly string[]).includes(raw);
    const problems: string[] = [];
    if (!known) problems.push(`"${raw}" is not a block in the catalogue (types.ts BLOCK_NAMES)`);

    const examplesPath = Object.keys(examplePaths).find((p) => base(p).toLowerCase() === `${raw}.examples.ts`);
    let examples: Example[] = [];
    if (!examplesPath) problems.push(`no blocks/${raw}.examples.ts`);
    else {
      const parsed = asExamples(examplePaths[examplesPath].examples);
      if (!parsed) problems.push(`blocks/${raw}.examples.ts does not export examples: {name, heading, data}[]`);
      else examples = parsed;
    }

    const componentPath = Object.keys(componentPaths).find((p) => base(p).toLowerCase() === `${raw}.tsx`);
    let Component: LabComponent | null = null;
    if (!componentPath) problems.push(`no blocks/${capital(raw)}.tsx`);
    else {
      const exported = componentPaths[componentPath][capital(raw)];
      if (typeof exported !== "function") problems.push(`${base(componentPath)} does not export a component named ${capital(raw)}`);
      else Component = exported as LabComponent;
    }
    if (examplesPath && examples.length === 0 && problems.length === 0) problems.push(`blocks/${raw}.examples.ts has no examples`);
    blocks.push({ name: raw as BlockName, examples, Component, problem: problems.length ? problems.join("; ") : null });
  }
  return blocks;
}

export const LAB_BLOCKS: LabBlock[] = discover(exampleFiles, componentFiles);
