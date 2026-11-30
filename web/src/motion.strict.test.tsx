import { act, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { CountUp } from "./motion";

// Every observed element is in view at once, as a figure that mounts late with its value already known.
class SeenAtOnce {
  constructor(private cb: IntersectionObserverCallback) {}
  observe() {
    this.cb([{ isIntersecting: true } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
  disconnect() {}
  unobserve() {}
  takeRecords() {
    return [];
  }
}

beforeEach(() => {
  vi.stubGlobal("IntersectionObserver", SeenAtOnce);
  vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance"] });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("reaches the real figure under StrictMode instead of staying at zero", () => {
  render(
    <StrictMode>
      <span data-testid="fig">
        <CountUp value="SGD 1,600.00" />
      </span>
    </StrictMode>,
  );
  act(() => {
    vi.advanceTimersByTime(2000);
  });
  expect(screen.getByTestId("fig").textContent).toBe("SGD 1,600.00");
});
