import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Measured } from "./blocks";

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
