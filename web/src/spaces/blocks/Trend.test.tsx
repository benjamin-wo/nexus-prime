import { fireEvent, render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it, vi } from "vitest";

import type { TrendData } from "../types";
import { Trend } from "./Trend";
import { examples } from "./trend.examples";

const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "trend.css"), "utf8");
const find = (name: string) => {
  const e = examples.find((x) => x.name === name);
  if (!e) throw new Error(name);
  return e;
};
const show = (name: string) => {
  const e = find(name);
  return render(<Trend look="track" heading={e.heading} data={e.data} />);
};
const better = (d: TrendData, lowerIsBetter: boolean | null): TrendData => ({ ...d, lowerIsBetter });
const words = (c: HTMLElement) => c.querySelector(".trend-words")?.textContent;

describe("Trend examples", () => {
  it("cover empty, one, typical, full and longest", () => {
    const names = examples.map((e) => e.name);
    for (const n of ["empty", "one", "typical", "full", "longest"]) expect(names).toContain(n);
    for (const e of examples) expect(e.heading.length).toBeLessThanOrEqual(40);
  });

  it.each(examples.map((e) => e.name))("draws %s from the figures as given", (name) => {
    const e = find(name);
    const { container } = show(name);
    // The frame draws the heading; when that is the measure's name the block does not say it again.
    if (e.heading.toLowerCase() !== e.data.measure.toLowerCase()) expect(container.textContent).toContain(e.data.measure);
    if (e.data.target) expect(container.textContent).toContain(e.data.target.text);
    const n = e.data.points.length;
    if (n > 0) {
      expect(container.textContent).toContain(e.data.points[0].value.text);
      expect(container.textContent).toContain(e.data.points[n - 1].value.text);
      expect(container.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/); // dates come as text
    }
    expect(container.querySelectorAll("[id]")).toHaveLength(0);
    expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelectorAll("path[d*=NaN], circle[cx=NaN], circle[cy=NaN], line[y1=NaN]")).toHaveLength(0);
  });
});

describe("Trend states", () => {
  it("is designed with no results, with and without a target", () => {
    const a = show("empty");
    expect(screen.getByText("No results yet")).toBeInTheDocument();
    expect(words(a.container)).toBe("Log a result and your line starts here.");
    expect(a.container.querySelector(".trend-target")).not.toBeNull();
    expect(a.container.querySelector(".trend-latest")).toBeNull();
    a.unmount();
    const b = show("empty, no target");
    expect(b.container.querySelector(".trend-target")).toBeNull();
    expect(screen.queryByText("Target")).toBeNull();
  });

  it("says one result so far, against the target", () => {
    const { container } = show("one");
    expect(screen.getByText("One result so far")).toBeInTheDocument();
    expect(container.querySelector(".trend-figure")?.textContent).toBe("28:40");
    expect(words(container)).toBe("Log another result to see which way it is heading.");
    expect(container.querySelector(".trend-gap")).not.toBeNull();
    expect(container.querySelector(".trend-line")).toBeNull();
  });

  it("leaves the chart out for one result with no target: a lone dot says nothing", () => {
    const one = examples.find((e) => e.name === "one")!;
    const { container } = render(<Trend look="track" heading={one.heading} data={{ ...one.data, target: null }} />);
    expect(container.querySelector(".trend-figure")?.textContent).toBe("28:40");
    expect(container.querySelector(".trend-svg")).toBeNull();
  });

  it("does not repeat a heading that is the measure's own name", () => {
    const one = examples.find((e) => e.name === "one")!;
    const { container } = render(<Trend look="track" heading="5 KM time" data={{ ...one.data, unit: "" }} onAction={() => undefined} />);
    expect(container.querySelector(".trend-measure")?.textContent).toBe("One result so far");
    expect(screen.getAllByText("One result so far")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Log 5 km time" })).toBeInTheDocument();
  });

  it("writes first and latest, and heads toward a lower target when a time falls", () => {
    const { container } = show("typical");
    const ends = [...container.querySelectorAll(".trend-end")].map((e) => e.textContent);
    expect(ends).toEqual(["First31:051 Sep", "Latest27:126 Oct"]);
    expect(words(container)).toBe("Down 3:53 since your first result. Heading toward your target.");
    expect(container.querySelectorAll("svg circle")).toHaveLength(6);
  });

  it("says moving away when the line goes the other way", () => {
    expect(words(show("wrong way").container)).toBe("Up 1.6 kg since your first result. Moving away from your target.");
  });

  it("says toward for a rising count with a higher target", () => {
    expect(words(show("higher is better").container)).toBe("Up 10 reps since your first result. Heading toward your target.");
  });

  it("says when the target is reached", () => {
    expect(words(show("reached").container)).toBe("Down 2:52 since your first result. That reaches your target.");
  });

  it("holds steady, with no target and no better or worse", () => {
    const { container } = show("flat, no target");
    expect(words(container)).toBe("No change since your first result.");
  });

  it("stays neutral without a target unless the measure says which way is better", () => {
    const e = find("typical");
    const data: TrendData = { ...e.data, target: null };
    const a = render(<Trend look="track" heading="" data={better(data, null)} />);
    expect(words(a.container)).toBe("Down 3:53 since your first result.");
    a.unmount();
    const b = render(<Trend look="track" heading="" data={better(data, true)} />);
    expect(words(b.container)).toBe("Down 3:53 since your first result. Moving the right way.");
    b.unmount();
    const c = render(<Trend look="track" heading="" data={better(data, false)} />);
    expect(words(c.container)).toBe("Down 3:53 since your first result. Moving the wrong way.");
  });

  it("does not guess which way is better from the target", () => {
    const e = find("typical");
    const { container } = render(<Trend look="track" heading="" data={better(e.data, null)} />);
    expect(words(container)).toBe("Down 3:53 since your first result.");
  });

  it("offers Log only with onAction, and hands up log_result for the measure", () => {
    const e = find("typical");
    const a = render(<Trend look="track" heading="" data={e.data} />);
    expect(screen.queryByRole("button")).toBeNull();
    a.unmount();
    const onAction = vi.fn();
    render(<Trend look="track" heading="" data={e.data} onAction={onAction} />);
    fireEvent.click(screen.getByRole("button", { name: "Log 5 km time" }));
    expect(onAction).toHaveBeenCalledWith({ name: "log_result", itemId: e.data.itemId });
  });

  it("has a Log pill in the empty state too", () => {
    render(<Trend look="track" heading="" data={find("empty").data} onAction={() => {}} />);
    expect(screen.getByRole("button", { name: /^Log/ })).toBeInTheDocument();
  });

  it("takes two results on one day without dividing by zero", () => {
    const { container } = show("same day");
    expect(container.querySelector(".trend-line")?.getAttribute("d")).not.toContain("NaN");
  });

  it("draws sixty results as one line with only the first and latest marked", () => {
    const { container } = show("full");
    expect(container.querySelectorAll("svg circle")).toHaveLength(2);
    expect(container.querySelectorAll("ol li")).toHaveLength(60);
    expect(container.querySelector(".trend-line")?.getAttribute("d")?.match(/L/g)).toHaveLength(59);
  });

  it("lists every result for a screen reader, oldest first", () => {
    show("typical");
    const items = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toContain("1 Sep: 31:05");
    expect(items.indexOf("1 Sep: 31:05")).toBeLessThan(items.indexOf("6 Oct: 27:12"));
  });
});

describe("trend.css", () => {
  it("uses no colour literals, fixed heights, fixed or sticky positions or inner scroll", () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?)\(/i);
    expect(css).not.toMatch(/position:\s*(?:fixed|sticky)/);
    expect(css).not.toMatch(/overflow(?:-[xy])?:\s*(?:auto|scroll)/);
    expect(css).not.toMatch(/\n\s*(?:max-)?height:\s*\d+px/);
    expect(css).not.toMatch(/font-family:(?!\s*var\()/);
  });
});

describe("trend.css Log pill", () => {
  it("is 44px", () => {
    expect(css).toMatch(/\.trend-log \{[^}]*min-height: 44px/);
  });
});

describe("Trend with numbers hidden (numbers-free)", () => {
  const hidden = (over: Partial<TrendData> = {}): TrendData => ({
    itemId: "m-weight",
    measure: "Morning weight",
    unit: "",
    points: [],
    target: null,
    direction: "down",
    change: "down",
    lowerIsBetter: true,
    hidden: true,
    checkIns: 5,
    targetSet: true,
    ...over,
  });

  it("says which way it moved, how many check-ins and that a target is set, with no figure", () => {
    const { container } = render(<Trend look="track" heading="Weight" data={hidden()} />);
    const text = container.textContent ?? "";
    expect(text).toContain("5 check-ins");
    expect(text).toContain("Heading down");
    expect(text).toContain("The right way");
    expect(text).toContain("target is set");
    expect(text).not.toMatch(/\d\d/); // no figure of the body: only the count of check-ins
    expect(container.querySelector("svg.trend-svg")).toBeNull();
  });

  it("stays useful with no check-ins or no target, and keeps the Log button", () => {
    const onAction = vi.fn();
    const { container } = render(<Trend look="track" heading="Weight" data={hidden({ checkIns: 0, direction: null, change: null, targetSet: false })} onAction={onAction} />);
    expect(container.textContent).toContain("No check-ins yet");
    expect(container.textContent).toContain("No target set");
    fireEvent.click(screen.getByRole("button", { name: "Log Morning weight" }));
    expect(onAction).toHaveBeenCalledWith({ name: "log_result", itemId: "m-weight" });
  });
});
