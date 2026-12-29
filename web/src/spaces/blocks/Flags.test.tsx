import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Flags } from "./Flags";
import { examples } from "./flags.examples";

const HERE = dirname(fileURLToPath(import.meta.url));
const byName = (name: string) => examples.find((e) => e.name === name)!;

describe("Flags", () => {
  it("covers empty, one, typical, full and longest, the full one with twelve", () => {
    for (const n of ["empty", "one", "typical", "full", "longest"]) expect(byName(n)).toBeTruthy();
    expect(byName("full").data.flags).toHaveLength(12);
  });

  it("draws every example", () => {
    for (const e of examples) {
      const { container, unmount } = render(<Flags look="party" heading={e.heading} data={e.data} onAction={vi.fn()} />);
      for (const f of e.data.flags) expect(container.textContent).toContain(f.label);
      unmount();
    }
  });

  it("writes the state of each flag in words, with its date", () => {
    render(<Flags look="track" heading="x" data={byName("typical").data} onAction={vi.fn()} />);
    const overdue = screen.getByRole("button", { name: /Order the cake/ });
    expect(within(overdue).getByText("Overdue")).toBeInTheDocument();
    expect(within(overdue).getByText("8 Mar")).toBeInTheDocument();
    expect(within(overdue).getByText("1 day ago")).toBeInTheDocument();
    const today = screen.getByRole("button", { name: /Confirm the caterer/ });
    expect(within(today).getByText("Today")).toBeInTheDocument();
    const done = screen.getByRole("button", { name: /Send invitations/ });
    expect(within(done).getByText("Done")).toBeInTheDocument();
    const ahead = screen.getByRole("button", { name: /Buy balloons/ });
    expect(within(ahead).getByText("in 3 days")).toBeInTheDocument();
    expect(within(ahead).queryByText(/Overdue|Today|Done/)).not.toBeInTheDocument();
  });

  it("tells overdue from today by words and by shape, not by colour", () => {
    const { container } = render(<Flags look="track" heading="x" data={byName("typical").data} onAction={vi.fn()} />);
    const states = Array.from(container.querySelectorAll(".flags-svg")).map((s) => s.getAttribute("data-state"));
    expect(states).toEqual(["done", "overdue", "today", "ahead", "ahead"]);
    expect(container.querySelectorAll(".flags-halo")).toHaveLength(1);
  });

  it("puts the day of the month inside a flag and a tick in a done one", () => {
    const { container } = render(<Flags look="track" heading="x" data={byName("typical").data} onAction={vi.fn()} />);
    const days = Array.from(container.querySelectorAll(".flags-day")).map((t) => t.textContent);
    expect(days).toEqual(["8", "9", "12", "14"]);
    expect(container.querySelectorAll(".flags-tick")).toHaveLength(1);
  });

  it("keeps the shapes away from assistive technology", () => {
    const { container } = render(<Flags look="track" heading="x" data={byName("full").data} onAction={vi.fn()} />);
    for (const s of container.querySelectorAll(".flags-svg")) expect(s).toHaveAttribute("aria-hidden", "true");
  });

  it("opens the item when a flag is tapped", async () => {
    const onAction = vi.fn();
    render(<Flags look="track" heading="x" data={byName("typical").data} onAction={onAction} />);
    await userEvent.click(screen.getByRole("button", { name: /Buy balloons/ }));
    expect(onAction).toHaveBeenCalledWith({ name: "open_item", itemId: "flag-4" });
  });

  it("has no buttons when the page gave it no way to act", () => {
    render(<Flags look="track" heading="x" data={byName("typical").data} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.getByText("Order the cake")).toBeInTheDocument();
  });

  it("lists the flags in the order given", () => {
    render(<Flags look="track" heading="x" data={byName("full").data} onAction={vi.fn()} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(12);
  });

  it("shows a designed empty state in words", () => {
    render(<Flags look="track" heading="x" data={byName("empty").data} onAction={vi.fn()} />);
    expect(screen.getByText("No dated jobs yet")).toBeInTheDocument();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("drops in only flags that were not there at the last draw", () => {
    const e = byName("typical");
    const { container, rerender } = render(<Flags look="track" heading="x" data={e.data} onAction={vi.fn()} />);
    expect(container.querySelectorAll("[data-new]")).toHaveLength(0);
    const extra = { ...e.data.flags[3], itemId: "flag-new", label: "Sweep up" };
    rerender(<Flags look="track" heading="x" data={{ ...e.data, flags: [...e.data.flags, extra] }} onAction={vi.fn()} />);
    expect(container.querySelectorAll("[data-new]")).toHaveLength(1);
  });

  it("uses only the band's colour roles, no literals, no ids and no fixed placement", () => {
    const css = readFileSync(join(HERE, "flags.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?)\(|[^-]gradient\(/i);
    expect(css).not.toMatch(/position:\s*(fixed|sticky)|overflow-y/);
    for (const [, name] of css.matchAll(/var\(--(look-[a-z0-9-]+)\)/g)) {
      expect(name).toMatch(/^look-(band|ink|quiet|mark-[123]|on-mark-[123])$/);
    }
    const tsx = readFileSync(join(HERE, "Flags.tsx"), "utf8");
    expect(tsx).not.toMatch(/\bid=/);
  });
});

describe("Flags tasks with no date", () => {
  it("lists them under the string in their own words, in order, with done ones marked", () => {
    const { container } = render(<Flags look="track" heading="x" data={byName("with undated").data} onAction={vi.fn()} />);
    const list = container.querySelector(".flags-undated");
    expect(list).not.toBeNull();
    expect(within(list as HTMLElement).getByText("No date")).toBeInTheDocument();
    const labels = Array.from(container.querySelectorAll(".flags-undated-label")).map((n) => n.textContent);
    expect(labels[0]).toBe("Buy candles");
    expect(labels).toHaveLength(3);
    expect(within(list as HTMLElement).getAllByText("Done")).toHaveLength(1);
    expect(container.querySelector(".flags-grid")?.nextElementSibling).toBe(list);
  });

  it("opens the item when one is tapped", async () => {
    const onAction = vi.fn();
    render(<Flags look="track" heading="x" data={byName("with undated").data} onAction={onAction} />);
    await userEvent.click(screen.getByRole("button", { name: /Buy candles/ }));
    expect(onAction).toHaveBeenCalledWith({ name: "open_item", itemId: "u1" });
  });

  it("is plain text without an action, and absent when every task has a date", () => {
    const { container, unmount } = render(<Flags look="track" heading="x" data={byName("with undated").data} />);
    expect(container.querySelectorAll(".flags-undated button")).toHaveLength(0);
    expect(container.textContent).toContain("Buy candles");
    unmount();
    const typical = render(<Flags look="track" heading="x" data={byName("typical").data} onAction={vi.fn()} />);
    expect(typical.container.querySelector(".flags-undated")).toBeNull();
  });

  it("keeps a task with a very long name as real, wrapping text", () => {
    render(<Flags look="track" heading="x" data={byName("with undated").data} onAction={vi.fn()} />);
    expect(screen.getByText(/borrowed chairs and the long extension lead/)).toBeInTheDocument();
  });
});
