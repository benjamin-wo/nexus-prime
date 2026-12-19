import { act, render } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { newKeys, Roll, splitRoll } from "./motion";

describe("splitRoll", () => {
  it("cuts a formatted figure into digits and the runs between them, keeping every character", () => {
    expect(splitRoll("SGD 1,842.60")).toEqual([
      { text: "SGD " },
      { digit: 1 },
      { text: "," },
      { digit: 8 },
      { digit: 4 },
      { digit: 2 },
      { text: "." },
      { digit: 6 },
      { digit: 0 },
    ]);
  });

  it("keeps a sign, a percent and a placeholder as text", () => {
    expect(splitRoll("-3.5%")).toEqual([{ text: "-" }, { digit: 3 }, { text: "." }, { digit: 5 }, { text: "%" }]);
    expect(splitRoll("…")).toEqual([{ text: "…" }]);
    expect(splitRoll("")).toEqual([]);
  });

  it("joins back to the value it was given", () => {
    for (const value of ["S$1,234.50", "−12.00", "71%", "1 234,56 €", "–"]) {
      const text = splitRoll(value)
        .map((p) => ("digit" in p ? String(p.digit) : p.text))
        .join("");
      expect(text).toBe(value);
    }
  });
});

describe("newKeys", () => {
  it("is every key the list hasn't seen, in order", () => {
    expect(newKeys(new Set(["a", "b"]), ["c", "a", "b", "d"])).toEqual(["c", "d"]);
  });

  it("is none for a list's first batch, or when the list was empty before", () => {
    expect(newKeys(new Set(), ["a", "b"])).toEqual([]);
    expect(newKeys(new Set(["a"]), [])).toEqual([]);
  });

  it("is none when nothing is the same as before: that is another list, not an addition", () => {
    expect(newKeys(new Set(["a", "b"]), ["x", "y"])).toEqual([]);
  });

  it("is none when nothing was added", () => {
    expect(newKeys(new Set(["a", "b"]), ["b", "a"])).toEqual([]);
  });
});

describe("Roll", () => {
  afterEach(() => vi.unstubAllGlobals());
  const digits = (el: HTMLElement) => [...el.querySelectorAll<HTMLElement>(".roll-d")].map((d) => d.style.getPropertyValue("--roll-n"));

  /** matchMedia: motion allowed; an IntersectionObserver that reports `visible` as soon as it observes. */
  const setup = (visible: boolean) => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => ({ matches: false, media: query, addEventListener: () => {}, removeEventListener: () => {} })),
    );
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        constructor(private cb: (e: { isIntersecting: boolean }[]) => void) {}
        observe() {
          this.cb([{ isIntersecting: visible }]);
        }
        disconnect() {}
      },
    );
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => frames.push(cb));
    vi.stubGlobal("cancelAnimationFrame", () => {});
    return () => act(() => frames.splice(0).forEach((f) => f(performance.now())));
  };

  it("reaches its final digits under StrictMode, for a figure already in view when it mounts", () => {
    const flush = setup(true);
    const { container } = render(
      <StrictMode>
        <Roll value="SGD 1,600.00" />
      </StrictMode>,
    );
    flush();
    expect(digits(container)).toEqual(["1", "6", "0", "0", "0", "0"]);
    expect(container.querySelector(".sr-only")).toHaveTextContent("SGD 1,600.00");
  });

  it("reaches its final digits under StrictMode when the value arrives after the figure mounted", () => {
    const flush = setup(true);
    const { container, rerender } = render(
      <StrictMode>
        <Roll value="…" />
      </StrictMode>,
    );
    flush();
    rerender(
      <StrictMode>
        <Roll value="SGD 1,600.00" />
      </StrictMode>,
    );
    flush();
    expect(digits(container)).toEqual(["1", "6", "0", "0", "0", "0"]);
    expect(container.querySelector(".sr-only")).toHaveTextContent("SGD 1,600.00");
  });

  it("rolls to the new digits when the value changes", () => {
    const flush = setup(true);
    const { container, rerender } = render(
      <StrictMode>
        <Roll value="10.00" />
      </StrictMode>,
    );
    flush();
    rerender(
      <StrictMode>
        <Roll value="19.50" />
      </StrictMode>,
    );
    flush();
    expect(digits(container)).toEqual(["1", "9", "5", "0"]);
  });

  it("waits at zero until it is on screen, then rolls", () => {
    const flush = setup(false);
    const { container } = render(
      <StrictMode>
        <Roll value="42.00" />
      </StrictMode>,
    );
    flush();
    expect(digits(container)).toEqual(["0", "0", "0", "0"]);
    // the value is still said in full
    expect(container.querySelector(".sr-only")).toHaveTextContent("42.00");
  });
  it("rolls an id'd figure once per session: coming back shows it in place, and a changed value still rolls", () => {
    const flush = setup(true);
    const first = render(<Roll id="once" value="442.13" />);
    // Before its first frame it waits at zero, then rolls.
    expect(digits(first.container)).toEqual(["0", "0", "0", "0", "0"]);
    flush();
    expect(digits(first.container)).toEqual(["4", "4", "2", "1", "3"]);
    first.unmount();
    // Back on the page: already in place on the first paint, with no frame needed.
    const again = render(<Roll id="once" value="442.13" />);
    expect(digits(again.container)).toEqual(["4", "4", "2", "1", "3"]);
    again.unmount();
    // A figure without an id keeps rolling each time it mounts.
    const plain = render(<Roll value="442.13" />);
    expect(digits(plain.container)).toEqual(["0", "0", "0", "0", "0"]);
    plain.unmount();
    // A different value for the same id rolls to it.
    const changed = render(<Roll id="once" value="442.13" />);
    changed.rerender(<Roll id="once" value="450.00" />);
    flush();
    expect(digits(changed.container)).toEqual(["4", "5", "0", "0", "0"]);
  });

  it("never rolls under reduced motion", () => {
    setup(true);
    vi.stubGlobal("matchMedia", vi.fn((query: string) => ({ matches: true, media: query, addEventListener: () => {}, removeEventListener: () => {} })));
    const { container } = render(<Roll id="reduced" value="12.50" />);
    expect(digits(container)).toEqual(["1", "2", "5", "0"]);
  });
});
