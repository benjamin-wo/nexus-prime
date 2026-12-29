import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RollingText } from "./RollingText";

type Call = { el: Element; keyframes: Keyframe[]; options: KeyframeAnimationOptions };
let calls: Call[] = [];
let cancelled = 0;

function motionAllowed(allowed: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: !allowed && /reduce/.test(q), addEventListener() {}, removeEventListener() {} }));
}

beforeEach(() => {
  calls = [];
  cancelled = 0;
  motionAllowed(true);
  (HTMLElement.prototype as unknown as { animate: unknown }).animate = function (this: Element, keyframes: Keyframe[], options: KeyframeAnimationOptions) {
    calls.push({ el: this, keyframes, options });
    return { finished: new Promise(() => {}), cancel: () => void (cancelled += 1) };
  };
});
afterEach(() => {
  delete (HTMLElement.prototype as unknown as { animate?: unknown }).animate;
  vi.unstubAllGlobals();
});

const strips = () => calls.filter((c) => (c.el as HTMLElement).classList.contains("rt-s"));
const cells = (el: Element) => Array.from(el.querySelectorAll<HTMLElement>(".rt-c")).map((c) => c.dataset.c);

describe("RollingText: what is read and drawn", () => {
  it("has the finished text in the page once, as it was sent, and draws the rest from attributes", () => {
    const { container } = render(<p>{<RollingText text="S$1,240" />}</p>);
    expect(container.textContent).toBe("S$1,240");
    expect(screen.getAllByText("S$1,240")).toHaveLength(1);
    const visible = container.querySelector(".rt-v");
    expect(visible).toHaveAttribute("aria-hidden", "true");
    expect(visible?.textContent).toBe("");
    expect(Array.from(container.querySelectorAll(".rt-n")).map((n) => (n as HTMLElement).dataset.c)).toEqual(["1", "2", "4", "0"]);
  });

  it("never reformats: whatever the server sent is what is in the page", () => {
    for (const t of ["12:30", "18 of 24", "782 m", "No result yet", "1:12 to go", "-3.2 kg", "SGD 1,234,567.89"]) {
      const { container, unmount } = render(<RollingText text={t} />);
      expect(container.textContent).toBe(t);
      unmount();
    }
  });

  it("keeps a figure with digits on one line", () => {
    const { container } = render(<RollingText text="SGD 1,234.50 left" />);
    // only the figure; the words around it wrap as words do
    expect(container.querySelectorAll(".rt-w")).toHaveLength(1);
  });
});

describe("RollingText: when it changes", () => {
  it("rolls only the digit that changed, up when larger", () => {
    const { container, rerender } = render(<RollingText text="S$1,240" />);
    expect(calls).toEqual([]); // not in a browser with IntersectionObserver: no entrance, nothing at mount
    rerender(<RollingText text="S$1,260" />);
    const s = strips();
    expect(s).toHaveLength(1);
    expect(cells(s[0].el)).toEqual(["4", "5", "6"]);
    // the text is the new text at once, whatever is moving
    expect(container.textContent).toBe("S$1,260");
    // the strip is shown by its animation only, and the old digit's twin hides the final one for the same time
    expect(s[0].keyframes.every((k) => k.visibility === "visible")).toBe(true);
    expect(calls.filter((c) => (c.el as HTMLElement).classList.contains("rt-n"))).toHaveLength(1);
    expect(s[0].options.fill).toBe("backwards");
  });

  it("rolls down when smaller: the strip travels from its far end back to the near one", () => {
    const { rerender } = render(<RollingText text="S$1,260" />);
    rerender(<RollingText text="S$1,240" />);
    const [s] = strips();
    expect(cells(s.el)).toEqual(["4", "5", "6"]);
    const y = (k: Keyframe) => parseFloat(/,\s*(-?[\d.]+)%/.exec(String((k as { transform: string }).transform))![1]);
    expect(y(s.keyframes[0])).toBeLessThan(y(s.keyframes[1])); // from -66% to 0: the content moves down
  });

  it("staggers the columns of one figure and leaves unchanged ones alone", () => {
    const { rerender } = render(<RollingText text="12:30" />);
    rerender(<RollingText text="12:45" />);
    const s = strips();
    expect(s).toHaveLength(2);
    expect(s.map((c) => c.options.delay)).toEqual([0, 30]);
  });

  it("slides a new column in when the figure grows", () => {
    const { rerender } = render(<RollingText text="S$999" />);
    rerender(<RollingText text="S$1,000" />);
    const s = strips();
    expect(s).toHaveLength(4);
    // the new leading digit comes from an empty place
    expect(cells(s[0].el)).toEqual(["", "1"]);
  });

  it("does nothing for the same text, and nothing is queued behind a roll that is running", () => {
    const { rerender } = render(<RollingText text="5" />);
    rerender(<RollingText text="5" />);
    expect(calls).toEqual([]);
    rerender(<RollingText text="8" />);
    expect(strips()).toHaveLength(1);
    cancelled = 0;
    rerender(<RollingText text="3" />);
    // the roll in progress was cancelled and a new one started: one strip on the page, not two
    expect(cancelled).toBe(3);
    expect(document.querySelectorAll(".rt-s")).toHaveLength(1);
  });

  it("continues from the place the digit had reached, whichever way the next change goes", () => {
    const { rerender } = render(<RollingText text="0" />);
    rerender(<RollingText text="8" />);
    const strip = document.querySelector<HTMLElement>(".rt-s")!;
    expect(cells(strip)).toHaveLength(9); // places 0 to 8
    Object.defineProperty(strip, "offsetHeight", { value: 900, configurable: true });
    // half way: 400 of the strip's 900px, which is place 4
    const real = window.getComputedStyle;
    vi.spyOn(window, "getComputedStyle").mockImplementation((el: Element, pseudo?: string | null) =>
      el === strip ? ({ transform: "matrix(1, 0, 0, 1, 0, -400)", getPropertyValue: () => "" } as unknown as CSSStyleDeclaration) : real(el, pseudo),
    );
    rerender(<RollingText text="2" />); // 2 is below 8, so it turns round and goes down from place 4 to place 2
    const next = strips()[1];
    expect(cells(next.el)).toEqual(["2", "3", "4"]);
    const y = (k: Keyframe) => parseFloat(/,\s*(-?[\d.]+)%/.exec(String((k as { transform: string }).transform))![1]);
    expect(y(next.keyframes[0])).toBeCloseTo(-66.67, 1); // it starts at 4, which is where it was
    expect(y(next.keyframes[1])).toBeCloseTo(0, 5);
  });
});

describe("RollingText: the first time it is on the screen", () => {
  it("rolls its digits in from 0 once it is seen, not before", () => {
    let seen: (entries: { isIntersecting: boolean }[]) => void = () => {};
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        constructor(cb: typeof seen) {
          seen = cb;
        }
        observe() {}
        disconnect() {}
      },
    );
    const { container } = render(<RollingText text="S$1,204" />);
    expect(container.textContent).toBe("S$1,204"); // final text from the start
    expect(calls).toEqual([]);
    act(() => seen([{ isIntersecting: true }]));
    expect(strips()).toHaveLength(3);
    expect(cells(strips()[0].el)).toEqual(["0", "1"]);
    act(() => seen([{ isIntersecting: true }]));
    expect(strips()).toHaveLength(3); // once
  });
});

describe("RollingText: reduced motion", () => {
  it("shows the final text at once, with nothing animated and no strips", () => {
    motionAllowed(false);
    vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
    const { container, rerender } = render(<RollingText text="S$1,240" />);
    rerender(<RollingText text="S$1,260" />);
    expect(calls).toEqual([]);
    expect(container.querySelectorAll(".rt-s")).toHaveLength(0);
    expect(container.textContent).toBe("S$1,260");
    expect(Array.from(container.querySelectorAll(".rt-n")).map((n) => (n as HTMLElement).dataset.c)).toEqual(["1", "2", "6", "0"]);
  });
});
