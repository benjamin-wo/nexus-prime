import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { announceSpaceChanged, ARM_MS, firstChanged, useRevealChangedBlock, type RevealBlock } from "./spaceChat";

function Page({ id, blocks }: { id: string; blocks: RevealBlock[] }) {
  useRevealChangedBlock(id, blocks);
  return (
    <div>
      {blocks.map((b) => (
        <section key={b.key} data-space-block={b.key}>
          {b.signature}
        </section>
      ))}
    </div>
  );
}

const A = { key: "0:list", signature: "a1" };
const B = { key: "1:track", signature: "b1" };
let scrolled: string[];

beforeEach(() => {
  vi.useFakeTimers();
  scrolled = [];
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push((this as HTMLElement).dataset.spaceBlock ?? "");
  };
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => f());
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("firstChanged", () => {
  it("is the first block that is new or different, in page order", () => {
    const before = new Map([["a", "1"], ["b", "1"]]);
    expect(firstChanged(before, [{ key: "a", signature: "1" }, { key: "b", signature: "2" }])?.key).toBe("b");
    expect(firstChanged(before, [{ key: "c", signature: "1" }, { key: "a", signature: "1" }])?.key).toBe("c");
    expect(firstChanged(before, [{ key: "a", signature: "1" }])).toBeNull();
  });
});

describe("useRevealChangedBlock", () => {
  it("scrolls the block that changed after the chat said the space may have", () => {
    const view = render(<Page id="s1" blocks={[A, B]} />);
    act(() => announceSpaceChanged("s1"));
    view.rerender(<Page id="s1" blocks={[A, { ...B, signature: "b2" }]} />);
    expect(scrolled).toEqual(["1:track"]);
  });

  it("scrolls to a block that is new", () => {
    const view = render(<Page id="s1" blocks={[A]} />);
    act(() => announceSpaceChanged("s1"));
    view.rerender(<Page id="s1" blocks={[A, B]} />);
    expect(scrolled).toEqual(["1:track"]);
  });

  it("does nothing for a change the chat didn't announce", () => {
    const view = render(<Page id="s1" blocks={[A, B]} />);
    view.rerender(<Page id="s1" blocks={[{ ...A, signature: "a2" }, B]} />);
    expect(scrolled).toEqual([]);
  });

  it("does nothing when the reply left the page as it was, and scrolls only once", () => {
    const view = render(<Page id="s1" blocks={[A, B]} />);
    act(() => announceSpaceChanged("s1"));
    view.rerender(<Page id="s1" blocks={[A, B]} />);
    expect(scrolled).toEqual([]);
    view.rerender(<Page id="s1" blocks={[{ ...A, signature: "a2" }, B]} />);
    expect(scrolled).toEqual(["0:list"]);
    view.rerender(<Page id="s1" blocks={[{ ...A, signature: "a3" }, B]} />);
    expect(scrolled).toEqual(["0:list"]);
  });

  it("ignores another space's change and a change that comes too late", () => {
    const view = render(<Page id="s1" blocks={[A, B]} />);
    act(() => announceSpaceChanged("s2"));
    view.rerender(<Page id="s1" blocks={[{ ...A, signature: "a2" }, B]} />);
    act(() => announceSpaceChanged("s1"));
    act(() => void vi.advanceTimersByTime(ARM_MS + 1));
    view.rerender(<Page id="s1" blocks={[{ ...A, signature: "a3" }, B]} />);
    expect(scrolled).toEqual([]);
  });

  it("starts afresh on another space", () => {
    const view = render(<Page id="s1" blocks={[A]} />);
    act(() => announceSpaceChanged("s2"));
    view.rerender(<Page id="s2" blocks={[{ ...A, signature: "x" }]} />);
    expect(scrolled).toEqual([]);
  });
});
