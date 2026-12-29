import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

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
      expect(container.textContent).toContain(e.data.measure);
      unmount();
    }
  });

  it("writes the facts as text: what is left, the measure, done of total", () => {
    show("typical");
    expect(screen.getByText("16")).toBeInTheDocument();
    expect(screen.getByText("to go")).toBeInTheDocument();
    expect(screen.getByText("Push-ups")).toBeInTheDocument();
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

  it("pops in only the marks added since the last draw", () => {
    const e = byName("typical");
    const { container, rerender } = render(<Fill look="track" heading="x" data={e.data} />);
    expect(container.querySelectorAll("[data-new]")).toHaveLength(0);
    const more = { ...e.data, done: { text: "17", value: 17 }, remaining: { text: "13", value: 13 } };
    rerender(<Fill look="track" heading="x" data={more} />);
    expect(container.querySelectorAll("[data-new]")).toHaveLength(3);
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
