import { render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { becameReached, useEnter, useNewlyReached } from "./hooks";
import { allowMotion, quietObserver } from "./testing";

describe("becameReached", () => {
  it("is true only for the step from not reached to reached", () => {
    expect(becameReached(false, true)).toBe(true);
    expect(becameReached(null, true)).toBe(false); // opened already reached: not news
    expect(becameReached(true, true)).toBe(false);
    expect(becameReached(true, false)).toBe(false);
    expect(becameReached(false, false)).toBe(false);
  });
});

function Probe({ reached }: { reached: boolean }) {
  const n = useNewlyReached(reached);
  return <p data-testid="n">{n}</p>;
}

describe("useNewlyReached", () => {
  beforeEach(() => allowMotion(true));
  afterEach(() => vi.unstubAllGlobals());
  const count = (c: HTMLElement) => c.querySelector("[data-testid=n]")!.textContent;

  it("stays 0 when the page opens already reached, and when it stays reached", () => {
    const { container, rerender } = render(<Probe reached />);
    expect(count(container)).toBe("0");
    rerender(<Probe reached />);
    expect(count(container)).toBe("0");
  });

  it("counts once when a target is newly reached, and again only after it was lost and reached anew", () => {
    const { container, rerender } = render(<Probe reached={false} />);
    expect(count(container)).toBe("0");
    rerender(<Probe reached />);
    expect(count(container)).toBe("1");
    rerender(<Probe reached />);
    expect(count(container)).toBe("1");
    rerender(<Probe reached={false} />);
    rerender(<Probe reached />);
    expect(count(container)).toBe("2");
  });

  it("never counts under reduced motion", () => {
    allowMotion(false);
    const { container, rerender } = render(<Probe reached={false} />);
    rerender(<Probe reached />);
    expect(count(container)).toBe("0");
  });
});

function Enter() {
  const [ref, state] = useEnter<HTMLDivElement>();
  return <div ref={ref} data-testid="e" data-enter={state} />;
}

describe("useEnter", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is entered at once under reduced motion", () => {
    allowMotion(false);
    quietObserver();
    const { getByTestId } = render(<Enter />);
    expect(getByTestId("e").dataset.enter).toBe("in");
  });

  it("waits for the element to come into view, then stays entered", () => {
    allowMotion(true);
    let report: ((entries: { isIntersecting: boolean }[]) => void) | null = null;
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        constructor(f: (entries: { isIntersecting: boolean }[]) => void) {
          report = f;
        }
        observe() {}
        disconnect() {}
      },
    );
    const { getByTestId, rerender } = render(<Enter />);
    expect(getByTestId("e").dataset.enter).toBe("pending"); // jsdom boxes are empty: not in the window
    report!([{ isIntersecting: true }]);
    rerender(<Enter />);
    expect(getByTestId("e").dataset.enter).toBe("in");
  });
});
