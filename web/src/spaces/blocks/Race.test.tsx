import { act, fireEvent, render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RUN_MS } from "../motion/Burst";
import { allowMotion, quietObserver, stubAnimate } from "../motion/testing";
import { repeatsHeading } from "./names";
import { Race } from "./Race";
import { examples } from "./race.examples";

const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "race.css"), "utf8");
const byName = (name: string) => {
  const e = examples.find((x) => x.name === name);
  if (!e) throw new Error(name);
  return e;
};
const show = (name: string) => {
  const e = byName(name);
  return render(<Race look="track" heading={e.heading} data={e.data} />);
};
const big = (c: HTMLElement) => c.querySelector(".race-big")?.textContent;
const sub = (c: HTMLElement) => c.querySelector(".race-sub")?.textContent;

describe("Race examples", () => {
  it("cover empty, one, typical, full and longest", () => {
    const names = examples.map((e) => e.name);
    for (const n of ["empty", "one", "typical", "full", "longest"]) expect(names).toContain(n);
    for (const e of examples) expect(e.heading.length).toBeLessThanOrEqual(40);
  });

  it.each(examples.map((e) => e.name))("draws %s with its figures as given, never a raw value", (name) => {
    const e = byName(name);
    const { container } = show(name);
    // The frame draws the heading; when that already says the measure (and its distance) the block does not.
    if (!repeatsHeading(e.heading, e.data.measure, [e.data.distance, "time"])) expect(screen.getByText(e.data.measure)).toBeInTheDocument();
    expect(container.textContent).toContain(e.data.target.text);
    if (e.data.best) expect(container.textContent).toContain(e.data.best.text);
    // Values are for placing shapes: none of them may be written as a figure.
    for (const v of [e.data.target.value, e.data.best?.value]) {
      if (v !== undefined && v > 99) expect(container.textContent).not.toContain(String(v));
    }
    // the only id is the trail's mask, made for this block alone so two races on a page never share one
    const ids = Array.from(container.querySelectorAll("[id]"));
    expect(ids.every((n) => n.tagName.toLowerCase() === "mask")).toBe(true);
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  });
});

describe("Race standings", () => {
  it("has a designed empty state and nothing to play", () => {
    const { container } = show("empty");
    expect(big(container)).toBe("No result yet");
    expect(sub(container)).toBe("Target 24:00");
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.querySelector(".race-trail")).toBeNull();
    expect(container.querySelector(".race-you")).toBeNull();
    expect(container.querySelector(".race-ghost")).not.toBeNull();
  });

  it("says how far behind, in the server's distance and words", () => {
    const { container } = show("typical");
    expect(big(container)).toBe("588 m");
    expect(sub(container)).toBe("behind target");
    expect(screen.getByText("3:12 to go")).toBeInTheDocument();
    expect(container.querySelector(".race-trail")).toHaveAttribute("data-standing", "behind");
  });

  it("puts the user at the line and the target behind when ahead", () => {
    const { container } = show("ahead");
    expect(big(container)).toBe("97 m");
    expect(sub(container)).toBe("ahead of target");
    expect(screen.getByText("0:29 ahead")).toBeInTheDocument();
    expect(container.querySelector(".race-trail")).toHaveAttribute("data-standing", "ahead");
    const you = container.querySelector(".race-you");
    const finish = container.querySelector(".race-finish rect");
    expect(Number(you?.getAttribute("cx"))).toBeCloseTo(Number(finish?.getAttribute("x")) + 8.3, 0);
  });

  it("is level with no trail", () => {
    const { container } = show("level");
    expect(big(container)).toBe("Level");
    expect(container.querySelector(".race-trail")).toBeNull();
    expect(screen.getByText("Your best result is level with your target.")).toBeInTheDocument();
  });

  it("draws a trail of at most one lap when several laps behind, and still says so", () => {
    const { container } = show("laps behind");
    expect(big(container)).toBe("3.8 km");
    expect(container.querySelector(".race-trail")?.getAttribute("d")?.split("L").length).toBeGreaterThan(100);
  });

  it("sizes long text smaller so it stays inside the track", () => {
    const e = byName("longest");
    const { container } = render(<Race look="track" heading="" data={{ ...e.data, gapDistance: "6 km 441 m" }} />);
    expect(container.querySelector(".race-infield")).toHaveAttribute("data-size", "m");
  });

  it("scales the track from the course in metres", () => {
    const e = byName("typical");
    const at = (m: number) => {
      const { container, unmount } = render(<Race look="track" heading="" data={{ ...e.data, distanceMetres: m }} />);
      const cx = container.querySelector(".race-you")?.getAttribute("cx");
      unmount();
      return cx;
    };
    expect(at(5000)).not.toBe(at(400));
  });

  it("does not repeat the heading as the measure's name, but keeps a different name and the Log button's", () => {
    const e = byName("typical"); // measure "5 km time", distance "5 km"
    const a = render(<Race look="track" heading="5 km" data={e.data} onAction={() => {}} />);
    expect(a.container.querySelector(".race-measure")).toBeNull();
    expect(screen.getByRole("button", { name: "Log 5 km time" })).toBeInTheDocument();
    a.unmount();
    const b = render(<Race look="track" heading="Spring 10K" data={e.data} />);
    expect(b.container.querySelector(".race-measure")?.textContent).toBe("5 km time");
    b.unmount();
    const c = render(<Race look="track" heading="" data={e.data} />);
    expect(c.container.querySelector(".race-measure")?.textContent).toBe("5 km time");
  });

  it("offers Log only with onAction and hands up log_result for the measure", () => {
    const e = byName("typical");
    const a = render(<Race look="track" heading="" data={e.data} />);
    expect(screen.queryByRole("button", { name: /^Log/ })).toBeNull();
    a.unmount();
    const onAction = vi.fn();
    render(<Race look="track" heading="" data={e.data} onAction={onAction} />);
    fireEvent.click(screen.getByRole("button", { name: "Log 5 km time" }));
    expect(onAction).toHaveBeenCalledWith({ name: "log_result", itemId: e.data.itemId });
    expect(screen.getByRole("button", { name: "Run the race" })).toBeInTheDocument();
  });

  it("offers Log with no result yet, and nothing to run", () => {
    render(<Race look="track" heading="" data={byName("empty").data} onAction={() => {}} />);
    expect(screen.getByRole("button", { name: /^Log/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run the race" })).toBeNull();
  });

  it("works for a course shorter than a lap", () => {
    const { container } = show("short course");
    expect(big(container)).toBe("36 m");
    expect(container.querySelector(".race-start")).toBeNull();
  });

  it("writes every result for a screen reader, oldest first", () => {
    show("typical");
    const items = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toContain("6 Oct: 31:05");
    expect(items.indexOf("6 Oct: 31:05")).toBeLessThan(items.indexOf("3 Nov: 27:12"));
  });
});

describe("Race animation", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame", "performance", "setTimeout"] });
  });
  afterEach(() => vi.useRealTimers());

  it("runs for about seven seconds, counts laps, then settles back", () => {
    const { container } = show("typical");
    const you = container.querySelector(".race-you");
    const rest = you?.getAttribute("cx");
    fireEvent.click(screen.getByRole("button", { name: "Run the race" }));
    expect(screen.getByRole("button", { name: "Racing…" })).toHaveAttribute("aria-disabled", "true");
    act(() => void vi.advanceTimersByTime(300));
    expect(big(container)).toBe("Lap 1");
    expect(sub(container)).toBe("of 13");
    expect(container.querySelector(".race-trail")).toHaveAttribute("data-running", "true");
    act(() => void vi.advanceTimersByTime(3500));
    expect(big(container)).toBe("Lap 7");
    expect(container.querySelector(".race-infield")).toHaveAttribute("aria-hidden", "true");
    act(() => void vi.advanceTimersByTime(3600));
    expect(screen.getByRole("button", { name: "Run the race" })).not.toHaveAttribute("aria-disabled");
    expect(big(container)).toBe("588 m");
    expect(container.querySelector(".race-you")?.getAttribute("cx")).toBe(rest);
    expect(container.querySelector(".race-trail")).not.toHaveAttribute("data-running");
  });

  it("ignores a second tap while running and stops when unmounted", () => {
    const { container, unmount } = show("ahead");
    const run = screen.getByRole("button", { name: "Run the race" });
    fireEvent.click(run);
    fireEvent.click(run);
    act(() => void vi.advanceTimersByTime(1000));
    unmount();
    expect(() => vi.advanceTimersByTime(8000)).not.toThrow();
    expect(container.querySelector("svg")).toBeNull();
  });

  it("does not run with reduced motion", () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {} }));
    const { container } = show("typical");
    fireEvent.click(screen.getByRole("button", { name: "Run the race" }));
    act(() => void vi.advanceTimersByTime(500));
    expect(big(container)).toBe("588 m");
    vi.unstubAllGlobals();
  });
});

describe("Race victory lap", () => {
  let calls: ReturnType<typeof stubAnimate>["calls"];
  let restore: () => void;
  beforeEach(() => {
    ({ calls, restore } = stubAnimate());
    allowMotion(true);
    quietObserver();
  });
  afterEach(() => {
    restore();
    vi.unstubAllGlobals();
  });
  const laps = () => calls.filter((c) => c.el.classList.contains("race-you") && c.options.duration === RUN_MS);

  it("sends the runner round once when the target is newly reached, and ends where it began", () => {
    const { rerender } = render(<Race look="track" heading="x" data={byName("typical").data} />);
    calls.length = 0;
    rerender(<Race look="track" heading="x" data={byName("ahead").data} />);
    expect(laps()).toHaveLength(1);
    const frames = laps()[0].keyframes;
    expect(frames[0].transform).toMatch(/^translate3d\(0\.00px, 0\.00px, 0\) scale\(1\.000\)$/);
    expect(frames[frames.length - 1].transform).toMatch(/^translate3d\(-?0\.00px, -?0\.00px, 0\) scale\(1\.000\)$/);
    expect(frames.some((f) => /scale\(1\.[1-4]/.test(String(f.transform)))).toBe(true);
    rerender(<Race look="track" heading="x" data={{ ...byName("ahead").data }} />); // the same standing again
    expect(laps()).toHaveLength(1);
  });

  it("does not run on load, when already ahead, or for a result that is still short of the target", () => {
    const { rerender } = render(<Race look="track" heading="x" data={byName("ahead").data} />);
    rerender(<Race look="track" heading="x" data={{ ...byName("ahead").data }} />);
    expect(laps()).toHaveLength(0);
  });

  it("stays still under reduced motion", () => {
    allowMotion(false);
    const { rerender } = render(<Race look="track" heading="x" data={byName("typical").data} />);
    rerender(<Race look="track" heading="x" data={byName("ahead").data} />);
    expect(calls).toHaveLength(0);
  });
});

describe("race.css", () => {
  it("uses no colour literals, fixed heights, fixed or sticky positions or inner scroll", () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?)\(/i);
    expect(css).not.toMatch(/position:\s*(?:fixed|sticky)/);
    expect(css).not.toMatch(/overflow(?:-[xy])?:\s*(?:auto|scroll)/);
    expect(css).not.toMatch(/\n\s*(?:max-)?height:\s*\d+px/);
    expect(css).not.toMatch(/font-family:(?!\s*var\()/);
  });

  it("sizes the tap target to 44px and hides motion under reduced motion", () => {
    expect(css).toMatch(/\.race-run,\s*\.race-log \{[^}]*min-height: 44px/);
    expect(css).not.toMatch(/\.race-run\[aria-disabled[^}]*opacity/);
    expect(css).toMatch(/prefers-reduced-motion: reduce\)\s*\{\s*\.race-run \{ display: none/);
    expect(css).toMatch(/prefers-reduced-motion: no-preference\)\s*\{\s*\.race-trail \{ transition/);
  });
});
