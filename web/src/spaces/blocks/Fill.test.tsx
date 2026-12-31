import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type Call, allowMotion, stubAnimate } from "../motion/testing";

import { repeatsHeading } from "./names";
import { Fill } from "./Fill";
import { examples } from "./fill.examples";

const HERE = dirname(fileURLToPath(import.meta.url));
const byName = (name: string) => examples.find((e) => e.name === name)!;
const show = (name: string) => {
  const e = byName(name);
  return render(<Fill look="track" heading={e.heading} data={e.data} />);
};
const marks = (c: HTMLElement) => Array.from(c.querySelectorAll<HTMLElement>(".fill-mark"));

describe("Fill", () => {
  it("covers empty, one, typical, full and longest", () => {
    for (const n of ["empty", "one", "typical", "full", "longest"]) expect(byName(n)).toBeTruthy();
  });

  it("draws every example", () => {
    for (const e of examples) {
      const { container, unmount } = render(<Fill look="party" heading={e.heading} data={e.data} />);
      // The frame draws the heading; when that is the measure's name the block does not say it again.
      if (!repeatsHeading(e.heading, e.data.measure)) expect(container.textContent).toContain(e.data.measure);
      unmount();
    }
  });

  it("writes the facts as text: what is left, the measure, done of total", () => {
    const e = byName("typical");
    render(<Fill look="party" heading="Training" data={e.data} />);
    expect(screen.getByText("16")).toBeInTheDocument();
    expect(screen.getByText("to go")).toBeInTheDocument();
    expect(screen.getByText("Push-ups")).toBeInTheDocument();
    expect(screen.getByText("14 of 30")).toBeInTheDocument();
  });

  it("does not say the measure again under a heading that is its name, and Log still names it", () => {
    const e = byName("typical"); // its heading is "Push-ups", the measure's name
    const { container } = render(<Fill look="track" heading={e.heading} data={e.data} onAction={vi.fn()} />);
    expect(container.querySelector(".fill-measure")).toBeNull();
    expect(screen.getByRole("button", { name: "Log Push-ups" })).toBeInTheDocument();
    expect(screen.getByText("14 of 30")).toBeInTheDocument();
  });

  it("draws one solid mark per unit done and a dashed one per unit left", () => {
    const { container } = show("typical");
    const m = marks(container);
    expect(m).toHaveLength(30);
    expect(m.filter((x) => x.dataset.state === "on")).toHaveLength(14);
    expect(m.filter((x) => x.dataset.state === "off")).toHaveLength(16);
  });

  it("keeps the shapes away from assistive technology", () => {
    const { container } = show("typical");
    expect(container.querySelector(".fill-marks")).toHaveAttribute("aria-hidden", "true");
  });

  it("draws sixty marks at most, and a bar for more", () => {
    const full = show("full");
    expect(marks(full.container)).toHaveLength(60);
    full.unmount();
    const { container } = show("longest");
    expect(marks(container)).toHaveLength(0);
    expect(container.querySelector(".fill-bar")).toBeInTheDocument();
    expect(container.textContent).toContain("1,204 of 5,000");
  });

  it("falls back to the bar when told marks but the count is past sixty", () => {
    const e = byName("full");
    const data = { ...e.data, done: { text: "61", value: 61 }, total: { text: "70", value: 70 } };
    const { container } = render(<Fill look="track" heading="x" data={data} />);
    expect(marks(container)).toHaveLength(0);
    expect(container.querySelector(".fill-bar")).toBeInTheDocument();
  });

  it("says when the target is reached, and shows marks past it as round ones", () => {
    const { container } = show("past the target");
    expect(screen.getByText("Target reached")).toBeInTheDocument();
    expect(screen.getByText("26 of 20")).toBeInTheDocument();
    expect(marks(container).filter((x) => x.dataset.state === "over")).toHaveLength(6);
  });

  it("says the target is reached when it is met exactly", () => {
    show("reached");
    expect(screen.getByText("Target reached")).toBeInTheDocument();
  });

  it("does not claim a target is reached when none is set", () => {
    const e = byName("empty");
    render(<Fill look="track" heading="x" data={{ ...e.data, total: { text: "0", value: 0 }, remaining: { text: "0", value: 0 } }} />);
    expect(screen.queryByText("Target reached")).not.toBeInTheDocument();
    expect(screen.getByText("No target set yet")).toBeInTheDocument();
  });

  it("draws the final state with no animation api, and the same text from the first render", () => {
    const { container } = show("typical");
    expect(container.querySelectorAll("[data-new]")).toHaveLength(0);
    expect(container.querySelector(".fill-num")?.textContent).toBe("16");
    expect(marks(container).filter((m) => m.dataset.state === "on")).toHaveLength(14);
  });

  it("has no buttons when the page gave it no way to act", () => {
    show("typical");
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("hands up log_result for the measure when Log is tapped", async () => {
    const onAction = vi.fn();
    const e = byName("typical");
    render(<Fill look="track" heading={e.heading} data={e.data} onAction={onAction} />);
    await userEvent.click(screen.getByRole("button", { name: "Log Push-ups" }));
    expect(onAction).toHaveBeenCalledWith({ name: "log_result", itemId: e.data.itemId });
  });

  it("shows +1 beside Log when the count adds up, and hands up quick_add for the measure", async () => {
    const onAction = vi.fn();
    const e = byName("typical"); // its results add up (14 of 30 is a running total, not a best)
    render(<Fill look="track" heading={e.heading} data={e.data} onAction={onAction} />);
    const plusOne = screen.getByRole("button", { name: `Add 1 to ${e.data.measure}` });
    expect(plusOne).toBeInTheDocument();
    await userEvent.click(plusOne);
    expect(onAction).toHaveBeenCalledWith({ name: "quick_add", itemId: e.data.itemId });
  });

  it("has no +1 when results stand alone: a tap could only mean a result of 1, not another unit of a best", () => {
    const e = byName("stand alone");
    render(<Fill look="track" heading={e.heading} data={e.data} onAction={vi.fn()} />);
    expect(screen.queryByRole("button", { name: `Add 1 to ${e.data.measure}` })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: `Log ${e.data.measure}` })).toBeInTheDocument();
  });

  it("has no +1 without a way to act, even when the count adds up", () => {
    const e = byName("typical");
    render(<Fill look="track" heading={e.heading} data={e.data} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("keeps Log on a reached target and a bar", () => {
    for (const n of ["reached", "longest"]) {
      const e = byName(n);
      const { unmount } = render(<Fill look="track" heading={e.heading} data={e.data} onAction={vi.fn()} />);
      expect(screen.getByRole("button", { name: `Log ${e.data.measure}` })).toBeInTheDocument();
      unmount();
    }
  });

  it("puts the words under the figure for a long name or a wide figure", () => {
    const stacked = (name: string, acting = true) => {
      const e = byName(name);
      const { container, unmount } = render(
        <Fill look="track" heading="x" data={e.data} onAction={acting ? vi.fn() : undefined} />,
      );
      const v = container.querySelector(".fill-head")!.hasAttribute("data-stacked");
      unmount();
      return v;
    };
    expect(stacked("typical")).toBe(false);
    expect(stacked("longest")).toBe(true);
    expect(byName("longest").data.measure.length).toBeGreaterThan(20);
  });

  it("uses only the band's colour roles, no literals and no fixed placement", () => {
    const css = readFileSync(join(HERE, "fill.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?)\(|gradient\(/i);
    expect(css).not.toMatch(/position:\s*(fixed|sticky)|overflow-y|\bid=/);
    for (const [, name] of css.matchAll(/var\(--(look-[a-z0-9-]+)\)/g)) {
      expect(name).toMatch(/^look-(band|ink|quiet|mark-[123]|on-mark-[123])$/);
    }
  });
});

describe("Fill when results stand alone", () => {
  it("says Best, so the figure never reads as a running total", () => {
    show("stand alone");
    expect(screen.getByText("Best 20 of 30")).toBeInTheDocument();
    expect(screen.queryByText("20 of 30")).not.toBeInTheDocument();
    expect(screen.getByText("10")).toBeInTheDocument();
  });

  it("keeps the plain wording when results add up", () => {
    show("typical");
    expect(screen.getByText("14 of 30")).toBeInTheDocument();
    expect(screen.queryByText(/Best/)).not.toBeInTheDocument();
  });

  it("still says the target is reached, with the best result past it", () => {
    show("stand alone reached");
    expect(screen.getByText("Target reached")).toBeInTheDocument();
    expect(screen.getByText("Best 33 of 30")).toBeInTheDocument();
  });
});

describe("Fill motion", () => {
  let calls: Call[];
  let restore: () => void;
  beforeEach(() => {
    ({ calls, restore } = stubAnimate());
    allowMotion(true);
  });
  afterEach(() => {
    restore();
    vi.unstubAllGlobals();
  });
  const springs = () => calls.filter((c) => (c.el as HTMLElement).classList.contains("fill-mark"));
  const more = (n: number) => {
    const e = byName("typical");
    const left = 30 - n;
    return { ...e.data, done: { text: String(n), value: n }, remaining: { text: String(left), value: left }, fraction: n / 30 };
  };

  it("springs the marks that were just filled in, one after another and quickly, and nothing else", () => {
    const e = byName("typical");
    const { rerender } = render(<Fill look="track" heading="x" data={e.data} />);
    calls.length = 0;
    rerender(<Fill look="track" heading="x" data={more(17)} />);
    const s = springs();
    expect(s).toHaveLength(3);
    expect(s.map((c) => c.options.delay)).toEqual([0, 40, 80]);
    expect(s.every((c) => String(c.options.easing).startsWith("linear("))).toBe(true);
    expect(s.map((c) => marks(document.body).indexOf(c.el as HTMLElement))).toEqual([14, 15, 16]);
  });

  it("shows the figure at once as the new text, rolling only what changed", () => {
    const e = byName("typical");
    const { container, rerender } = render(<Fill look="track" heading="x" data={e.data} />);
    rerender(<Fill look="track" heading="x" data={more(17)} />);
    expect(container.querySelector(".fill-num")?.textContent).toBe("13");
  });

  it("carries on from where things are when the count changes again, nothing queued", () => {
    const e = byName("typical");
    const { rerender } = render(<Fill look="track" heading="x" data={e.data} />);
    calls.length = 0;
    rerender(<Fill look="track" heading="x" data={more(16)} />);
    rerender(<Fill look="track" heading="x" data={more(18)} />);
    // 2 then 2 more: each mark once, the first two not touched again, none waits for another
    expect(springs().map((c) => marks(document.body).indexOf(c.el as HTMLElement))).toEqual([14, 15, 16, 17]);
    expect(springs().every((c) => !c.cancelled)).toBe(true);
    expect(springs().slice(2).map((c) => c.options.delay)).toEqual([0, 40]);
  });

  it("does not move a mark when the count goes down", () => {
    const e = byName("typical");
    const { rerender } = render(<Fill look="track" heading="x" data={e.data} />);
    calls.length = 0;
    rerender(<Fill look="track" heading="x" data={more(10)} />);
    expect(springs()).toHaveLength(0);
  });

  it("slides the bar by a custom property, so it carries on from where it is", () => {
    const e = byName("longest");
    const { container, rerender } = render(<Fill look="track" heading="x" data={e.data} />);
    const bar = container.querySelector<HTMLElement>(".fill-bar-on")!;
    const before = bar.style.getPropertyValue("--fill-f");
    rerender(<Fill look="track" heading="x" data={{ ...e.data, fraction: 0.9 }} />);
    expect(before).not.toBe("0.9");
    expect(container.querySelector<HTMLElement>(".fill-bar-on")!.style.getPropertyValue("--fill-f")).toBe("0.9");
  });

  describe("the burst", () => {
    const reachedNow = () => {
      const e = byName("reached");
      return e.data;
    };
    const dots = () => calls.filter((c) => (c.el as HTMLElement).classList.contains("mo-dot"));

    it("fires once when the target is newly reached, from the figure, in the look's own mark colours", () => {
      const e = byName("typical");
      const done = reachedNow();
      const { container, rerender } = render(<Fill look="track" heading="x" data={e.data} />);
      calls.length = 0;
      rerender(<Fill look="track" heading="x" data={done} />);
      expect(dots().length).toBeGreaterThan(8);
      expect(container.querySelector(".fill-num .mo-burst")).not.toBeNull();
      const colours = new Set(dots().map((c) => (c.el as HTMLElement).style.background));
      expect([...colours].every((c) => /var\(--look-mark-[123]\)/.test(c))).toBe(true);
      const once = dots().length;
      rerender(<Fill look="track" heading="x" data={{ ...done, done: { ...done.done } }} />);
      expect(dots()).toHaveLength(once);
    });

    it("does not fire on load, nor when it was already reached", () => {
      const done = reachedNow();
      const { rerender } = render(<Fill look="track" heading="x" data={done} />);
      expect(dots()).toHaveLength(0);
      rerender(<Fill look="track" heading="x" data={{ ...done, done: { text: "27", value: 27 } }} />);
      expect(dots()).toHaveLength(0);
    });

    it("does not fire under reduced motion", () => {
      allowMotion(false);
      const e = byName("typical");
      const { rerender } = render(<Fill look="track" heading="x" data={e.data} />);
      rerender(<Fill look="track" heading="x" data={reachedNow()} />);
      expect(dots()).toHaveLength(0);
      expect(springs()).toHaveLength(0);
    });
  });
});

describe("Fill with numbers hidden (numbers-free)", () => {
  const none = { text: "", value: 0 };
  const data = (fraction: number) => ({ itemId: "m-cal", measure: "Calories", done: none, total: none, remaining: none, shape: "bar" as const, fraction, addsUp: true, hidden: true });

  it("is a bar and a few words, with no count", () => {
    const { container } = render(<Fill look="track" heading="Today" data={data(0.6)} />);
    expect(container.textContent).toContain("More than halfway");
    expect(container.querySelector(".fill-bar-on")).not.toBeNull();
    expect(container.textContent).not.toMatch(/\d/);
  });

  it("says when the target is reached, and keeps +1 and Log", () => {
    const onAction = vi.fn();
    render(<Fill look="track" heading="Today" data={data(1)} onAction={onAction} />);
    expect(screen.getByText("Target reached")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Log Calories" })).toBeTruthy();
  });
});
