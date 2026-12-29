import { describe, expect, it } from "vitest";

import { discover, LAB_BLOCKS } from "./registry";

const Fake = () => null;

describe("the lab's registry", () => {
  it("finds every block's examples file and component by itself", () => {
    expect(LAB_BLOCKS.length).toBeGreaterThanOrEqual(2);
    const list = LAB_BLOCKS.find((b) => b.name === "list");
    expect(list?.problem).toBeNull();
    expect(list?.Component).toBeTypeOf("function");
    expect(list?.examples.map((e) => e.name)).toContain("typical");
  });

  it("lists a block with only one of the two files, with the reason", () => {
    const found = discover({ "../blocks/list.examples.ts": { examples: [{ name: "a", heading: "h", data: {} }] } }, {});
    expect(found).toHaveLength(1);
    expect(found[0].problem).toMatch(/no blocks\/List\.tsx/);
    const other = discover({}, { "../blocks/Fill.tsx": { Fill } });
    expect(other[0].problem).toMatch(/no blocks\/fill\.examples\.ts/);
  });

  it("names a component that is not exported by the block's name, and bad examples", () => {
    const found = discover(
      { "../blocks/fill.examples.ts": { examples: "nope" } },
      { "../blocks/Fill.tsx": { Other: Fake } },
    );
    expect(found[0].problem).toMatch(/does not export examples/);
    expect(found[0].problem).toMatch(/does not export a component named Fill/);
  });

  it("rejects a name that is not in the catalogue, and an empty examples list", () => {
    const strange = discover({ "../blocks/zebra.examples.ts": { examples: [{ name: "a", heading: "h", data: {} }] } }, { "../blocks/Zebra.tsx": { Zebra: Fake } });
    expect(strange[0].problem).toMatch(/not a block in the catalogue/);
    const empty = discover({ "../blocks/list.examples.ts": { examples: [] } }, { "../blocks/List.tsx": { List: Fake } });
    expect(empty[0].problem).toMatch(/has no examples/);
  });

  it("is happy with a whole block", () => {
    const ok = discover({ "../blocks/list.examples.ts": { examples: [{ name: "a", heading: "h", data: {} }] } }, { "../blocks/List.tsx": { List: Fake } });
    expect(ok[0].problem).toBeNull();
  });
});

const Fill = Fake;
