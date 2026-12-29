// @vitest-environment node
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import {
  BLOCK_NAMES,
  BLOCK_STATUSES,
  BLOCKS,
  fallbackChain,
  ITEM_KINDS,
  LAYOUT_LIMITS,
  LOOKS,
  type BlockName,
  type Layout,
} from "./types";

/**
 * The shared fixture is built by the server's tests from `nexus.domain.blocks`. These tests hold the
 * web types to it, so a change on one side without the other fails here or there.
 */

type FixtureBlock = {
  name: BlockName;
  version: number;
  question: string;
  kinds: string[];
  reference: string;
  limits: { max_items: number | null; max_units: number | null; beyond: string; needs: string[] };
  fallback: BlockName | null;
  status: string;
};
type Fixture = {
  looks: string[];
  item_kinds: string[];
  statuses: string[];
  layout_limits: { max_blocks: number; max_heading: number; max_block_items: number };
  blocks: FixtureBlock[];
  chains: Record<string, string[]>;
  layout_cases: { name: string; items: { id: string; kind: string }[]; layout: Layout; problems: string[] }[];
};

const HERE = dirname(fileURLToPath(import.meta.url));
const fixture: Fixture = JSON.parse(
  readFileSync(join(HERE, "../../../tests/unit/fixtures/blocks_contract.json"), "utf-8"),
);

describe("the block contract matches the server's", () => {
  it("has the same looks, item kinds, statuses and block names, in order", () => {
    expect([...LOOKS]).toEqual(fixture.looks);
    expect([...ITEM_KINDS]).toEqual(fixture.item_kinds);
    expect([...BLOCK_STATUSES]).toEqual(fixture.statuses);
    expect([...BLOCK_NAMES]).toEqual(fixture.blocks.map((b) => b.name));
    expect(Object.keys(BLOCKS)).toEqual([...BLOCK_NAMES]);
  });

  it("has the same layout limits", () => {
    expect(LAYOUT_LIMITS).toEqual({
      maxBlocks: fixture.layout_limits.max_blocks,
      maxHeading: fixture.layout_limits.max_heading,
      maxBlockItems: fixture.layout_limits.max_block_items,
    });
  });

  it.each(fixture.blocks.map((b) => [b.name, b] as const))("%s has the same entry", (name, server) => {
    const web = BLOCKS[name];
    expect(web).toEqual({
      name: server.name,
      version: server.version,
      question: server.question,
      kinds: server.kinds,
      reference: server.reference,
      limits: {
        maxItems: server.limits.max_items,
        maxUnits: server.limits.max_units,
        beyond: server.limits.beyond,
        needs: server.limits.needs,
      },
      fallback: server.fallback,
      status: server.status,
    });
  });

  it("has the same fallback chains, and each ends at list or notes", () => {
    for (const name of BLOCK_NAMES) {
      const chain = fallbackChain(name);
      expect(chain).toEqual(fixture.chains[name]);
      expect(["list", "notes"]).toContain(chain[chain.length - 1]);
      const end = BLOCKS[chain[chain.length - 1]];
      for (const kind of BLOCKS[name].kinds) expect(end.kinds).toContain(kind);
    }
  });

  it("starts every block as a trial at version 1", () => {
    for (const name of BLOCK_NAMES) {
      expect(BLOCKS[name].version).toBe(1);
      expect(BLOCKS[name].status).toBe("trial");
    }
  });

  it("accepts every layout the server calls valid, and refuses none it names", () => {
    const valid = fixture.layout_cases.filter((c) => c.problems.length === 0);
    expect(valid.length).toBeGreaterThan(0);
    for (const c of valid) {
      const { blocks } = c.layout;
      expect(blocks.length).toBeGreaterThanOrEqual(1);
      expect(blocks.length).toBeLessThanOrEqual(LAYOUT_LIMITS.maxBlocks);
      const ids = new Map(c.items.map((i) => [i.id, i.kind]));
      for (const b of blocks) {
        expect(BLOCK_NAMES).toContain(b.block);
        expect(b.version).toBe(BLOCKS[b.block].version);
        expect(b.heading.length).toBeLessThanOrEqual(LAYOUT_LIMITS.maxHeading);
        const spec = BLOCKS[b.block];
        if (spec.reference === "one_measure") {
          // exactly one measure; its results come along and are never listed
          expect(b.items).toHaveLength(1);
          expect(ids.get(b.items[0])).toBe("measure");
        } else {
          for (const id of b.items) expect(spec.kinds).toContain(ids.get(id));
        }
        if (b.kinds !== undefined) {
          // kinds belong to list, and only when no ids are named
          expect(b.block).toBe("list");
          expect(b.items).toHaveLength(0);
          for (const k of b.kinds) expect(ITEM_KINDS).toContain(k);
        }
      }
    }
  });
});
