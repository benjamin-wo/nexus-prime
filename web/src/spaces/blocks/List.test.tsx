import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { LAYOUT_LIMITS, LOOKS, type ListData } from "../types";
import { examples } from "./list.examples";
import { List } from "./List";

const here = dirname(fileURLToPath(import.meta.url));
const byName = (name: string): ListData => {
  const found = examples.find((e) => e.name === name);
  if (!found) throw new Error(name);
  return found.data;
};

describe("List", () => {
  it("has an example for each state, with headings that fit a layout", () => {
    const names = examples.map((e) => e.name);
    for (const state of ["empty", "one", "typical", "full", "longest"]) expect(names).toContain(state);
    for (const e of examples) expect(e.heading.length).toBeLessThanOrEqual(LAYOUT_LIMITS.maxHeading);
  });

  it("draws every example in every look without throwing", () => {
    for (const look of LOOKS) {
      for (const example of examples) {
        const { container, unmount } = render(<List look={look} heading={example.heading} data={example.data} />);
        expect(container.firstElementChild).not.toBeNull();
        unmount();
      }
    }
  });

  it("says plainly when there is nothing", () => {
    render(<List look="track" heading="x" data={byName("empty")} onAction={vi.fn()} />);
    expect(screen.getByText("Nothing here yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("shows every row when there are no more than `visible`, with no See all", () => {
    render(<List look="party" heading="Three things" data={byName("short list, all shown")} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    expect(screen.queryByRole("button", { name: /see all/i })).toBeNull();
  });

  it("shows `visible` rows, then all of them behind See all, and back", async () => {
    const data = byName("typical");
    render(<List look="track" heading="Everything" data={data} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(data.visible);
    const more = screen.getByRole("button", { name: `See all ${data.rows.length}` });
    expect(more).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(more);
    expect(screen.getAllByRole("listitem")).toHaveLength(data.rows.length);
    const fewer = screen.getByRole("button", { name: "Show fewer" });
    expect(fewer).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(fewer);
    expect(screen.getAllByRole("listitem")).toHaveLength(data.visible);
  });

  it("clamps `visible` to at least one row", () => {
    render(<List look="track" heading="x" data={{ ...byName("typical"), visible: 0 }} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });

  it("writes each kind, the figure and whether a task is done, for a screen reader", () => {
    render(<List look="track" heading="Everything" data={{ ...byName("typical"), visible: 99 }} />);
    const items = screen.getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Task, done: Book the hall for Saturday");
    expect(items[1]).toHaveTextContent("Task: Order the cake");
    expect(items[2]).toHaveTextContent("Person: Maya Okafor");
    expect(items[3]).toHaveTextContent("Cost: Venue deposit");
    expect(items[3]).toHaveTextContent("SGD 250.00");
    expect(items[4]).toHaveTextContent("26 of 40");
    expect(items[5]).toHaveTextContent("Result: 5 km time");
    expect(items[6]).toHaveTextContent("Note: Ask about a quiet corner");
  });

  it("hands changes up as actions, and never changes data itself", async () => {
    const onAction = vi.fn();
    render(<List look="party" heading="Everything" data={byName("typical")} onAction={onAction} />);
    const done = screen.getByRole("checkbox", { name: "Book the hall for Saturday" });
    expect(done).toHaveAttribute("aria-checked", "true");
    await userEvent.click(done);
    expect(onAction).toHaveBeenLastCalledWith({ name: "toggle_task", itemId: "l1", done: false });
    const todo = screen.getByRole("checkbox", { name: "Order the cake" });
    expect(todo).toHaveAttribute("aria-checked", "false");
    await userEvent.click(todo);
    expect(onAction).toHaveBeenLastCalledWith({ name: "toggle_task", itemId: "l2", done: true });
    // the tick stays as the data says: the page changes the data and sends it back
    expect(todo).toHaveAttribute("aria-checked", "false");
    await userEvent.click(within(screen.getAllByRole("listitem")[2]).getByRole("button"));
    expect(onAction).toHaveBeenLastCalledWith({ name: "open_item", itemId: "l3" });
  });

  it("is plain text, with nothing to tap, when it has no onAction", () => {
    render(<List look="track" heading="Everything" data={byName("typical")} />);
    expect(screen.queryAllByRole("button").filter((b) => !/see all/i.test(b.textContent ?? ""))).toHaveLength(0);
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("keeps the longest text in the document, whole", () => {
    render(<List look="track" heading="x" data={byName("longest")} />);
    expect(screen.getByText(/Confirm with the caterer/)).toBeInTheDocument();
    expect(screen.getByText("SGD 1,234,567.89 for the whole menu, drinks and service")).toBeInTheDocument();
  });

  it("keeps ids out of its markup, so two on a page cannot collide", () => {
    const { container } = render(<List look="track" heading="x" data={byName("full")} />);
    for (const el of Array.from(container.querySelectorAll("[id]"))) expect(el.id).toMatch(/^[:«_r]/);
  });
});

describe("list.css", () => {
  const css = readFileSync(join(here, "list.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

  it("takes its colours only from the band's role tokens", () => {
    const allowed = /^--look-(band|ink|quiet|mark-[123]|on-mark-[123])$/;
    for (const [, name] of css.matchAll(/var\((--look-[\w-]+)/g)) expect(name).toMatch(allowed);
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|\brgba?\(|\bhsla?\(|gradient/i);
    expect(css).not.toMatch(/var\(--(bg|text|border|accent|status|rose|pal)-/);
  });

  it("has no fixed or sticky position, no scroll and no outer margin of its own", () => {
    expect(css).not.toMatch(/position:\s*(fixed|sticky)/);
    expect(css).not.toMatch(/overflow(-[xy])?:\s*(auto|scroll)/);
    expect(css).not.toMatch(/(?<![-\w])height:\s*\d+(\.\d+)?(rem|em|vh)\s*;/);
  });

  it("asks its container, not the screen, how wide it is", () => {
    expect(css).not.toMatch(/@media\s*\([^)]*(min|max)-width/);
    for (const [, name] of css.matchAll(/@container\s+([\w-]+)/g)) expect(name).toBe("space-block");
  });
});
