import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Measured, overflowWidth } from "./blocks";

describe("Measured", () => {
  let resized: () => void;
  let finish: () => void;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(run: () => void) {
          resized = run;
        }
        observe() {}
        disconnect() {}
      },
    );
    // Something inside is moving until `finish`, so checks wait for it together.
    const finished = new Promise<void>((resolve) => (finish = resolve));
    HTMLElement.prototype.getAnimations = () => [{ finished, playState: "running", effect: { getComputedTiming: () => ({ iterations: 1 }) } } as unknown as Animation];
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ width: 380, height: 100, left: 0, right: 380 } as DOMRect);
    vi.spyOn(Element.prototype, "scrollWidth", "get").mockReturnValue(900);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    delete (HTMLElement.prototype as Partial<HTMLElement>).getAnimations;
  });

  it("says once that a block does not fit, when two checks were waiting", async () => {
    const onOverflow = vi.fn();
    render(
      <Measured blockKey="0:fill" watch onOverflow={onOverflow}>
        <p>wide</p>
      </Measured>,
    );
    await act(() => vi.advanceTimersByTimeAsync(130));
    resized();
    await act(() => vi.advanceTimersByTimeAsync(130));
    expect(onOverflow).not.toHaveBeenCalled(); // both still wait
    finish();
    await act(() => vi.advanceTimersByTimeAsync(1600));
    expect(onOverflow).toHaveBeenCalledTimes(1);
  });
});

describe("overflowWidth", () => {
  afterEach(() => vi.restoreAllMocks());

  /** A 380 px box whose one inner part starts 100 px to its left, inside a wrapper that clips or does not. */
  function box(overflowX: string) {
    const el = document.createElement("div");
    el.innerHTML = `<div style="overflow-x: ${overflowX}"><i></i></div>`;
    document.body.append(el);
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      return (this.tagName === "I" ? { width: 380, height: 20, left: -100, right: 280 } : { width: 380, height: 20, left: 0, right: 380 }) as DOMRect;
    });
    return el;
  }

  it("ignores a part its own wrapper cuts off, such as a progress bar's unfilled side", () => {
    expect(overflowWidth(box("hidden"))).toBeNull();
  });

  it("still finds a part that sticks out where it can be seen", () => {
    expect(overflowWidth(box("visible"))).toBe(380);
  });
});
