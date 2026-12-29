import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { LAYOUT_LIMITS, LOOKS, type NotesData } from "../types";
import { examples } from "./notes.examples";
import { Notes } from "./Notes";

const here = dirname(fileURLToPath(import.meta.url));
const byName = (name: string): NotesData => {
  const found = examples.find((e) => e.name === name);
  if (!found) throw new Error(name);
  return found.data;
};

describe("Notes", () => {
  it("has an example for each state, with headings that fit a layout", () => {
    const names = examples.map((e) => e.name);
    for (const state of ["empty", "one", "typical", "full", "longest"]) expect(names).toContain(state);
    for (const e of examples) expect(e.heading.length).toBeLessThanOrEqual(LAYOUT_LIMITS.maxHeading);
  });

  it("draws every example in every look without throwing", () => {
    for (const look of LOOKS) {
      for (const example of examples) {
        const { container, unmount } = render(<Notes look={look} heading={example.heading} data={example.data} />);
        expect(container.firstElementChild).not.toBeNull();
        unmount();
      }
    }
  });

  it("says plainly when there are no notes", () => {
    render(<Notes look="party" heading="x" data={byName("empty")} onAction={vi.fn()} />);
    expect(screen.getByText("No notes yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("keeps the order it is given, newest first, with the date above the words", () => {
    render(<Notes look="track" heading="Notes" data={{ ...byName("typical"), visible: 9 }} />);
    const cards = screen.getAllByRole("listitem");
    expect(cards).toHaveLength(4);
    expect(cards[0]).toHaveTextContent("Tue 5 Jan");
    expect(cards[0]).toHaveTextContent("Ask Sam about the borrowed speaker.");
    expect(cards[3]).toHaveTextContent("Wed 30 Dec");
    expect(cards[0]).toHaveAttribute("data-first", "true");
    expect(cards[1]).toHaveAttribute("data-first", "false");
  });

  it("takes the three marks in turn", () => {
    render(<Notes look="track" heading="Notes" data={{ ...byName("typical"), visible: 9 }} />);
    expect(screen.getAllByRole("listitem").map((c) => c.getAttribute("data-mark"))).toEqual(["1", "2", "3", "1"]);
  });

  it("shows `visible` notes, then all of them behind See all, and back", async () => {
    const data = byName("full");
    render(<Notes look="party" heading="Notes" data={data} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(data.visible);
    await userEvent.click(screen.getByRole("button", { name: `See all ${data.notes.length}` }));
    expect(screen.getAllByRole("listitem")).toHaveLength(data.notes.length);
    await userEvent.click(screen.getByRole("button", { name: "Show fewer" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(data.visible);
  });

  it("has no See all when every note fits", () => {
    render(<Notes look="party" heading="Notes" data={byName("no dates")} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("leaves out the date line when a note has none", () => {
    const { container } = render(<Notes look="party" heading="Notes" data={byName("no dates")} />);
    expect(container.querySelector(".blk-notes-date")).toBeNull();
  });

  it("hands open_item up and is plain text without onAction", async () => {
    const onAction = vi.fn();
    const { unmount } = render(<Notes look="track" heading="Notes" data={byName("one")} onAction={onAction} />);
    await userEvent.click(screen.getByRole("button", { name: /Remember the candles/ }));
    expect(onAction).toHaveBeenCalledWith({ name: "open_item", itemId: "o1" });
    unmount();
    render(<Notes look="track" heading="Notes" data={byName("one")} />);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("keeps the longest text whole", () => {
    render(<Notes look="track" heading="x" data={byName("longest")} />);
    expect(screen.getByText(/A very long note that goes on across several paragraphs/)).toBeInTheDocument();
  });
});

describe("notes.css", () => {
  const css = readFileSync(join(here, "notes.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

  it("takes its colours only from the band's role tokens", () => {
    const allowed = /^--look-(band|ink|quiet|mark-[123]|on-mark-[123])$/;
    for (const [, name] of css.matchAll(/var\((--look-[\w-]+)/g)) expect(name).toMatch(allowed);
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|\brgba?\(|\bhsla?\(|gradient/i);
    expect(css).not.toMatch(/var\(--(bg|text|border|accent|status|rose|pal)-/);
  });

  it("has no fixed or sticky position, no scroll and no fixed height", () => {
    expect(css).not.toMatch(/position:\s*(fixed|sticky)/);
    expect(css).not.toMatch(/overflow(-[xy])?:\s*(auto|scroll)/);
    expect(css).not.toMatch(/(?<![-\w])height:\s*\d+(\.\d+)?(rem|em|vh)\s*;/);
  });

  it("asks its container, not the screen, how wide it is", () => {
    expect(css).not.toMatch(/@media\s*\([^)]*(min|max)-width/);
    for (const [, name] of css.matchAll(/@container\s+([\w-]+)/g)) expect(name).toBe("space-block");
  });
});
