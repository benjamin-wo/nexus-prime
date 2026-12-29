import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { examples } from "./table.examples";
import { initialOf, seatSpots, Table } from "./Table";

const byName = (name: string) => {
  const found = examples.find((e) => e.name === name);
  if (!found) throw new Error(name);
  return found.data;
};

describe("Table", () => {
  it("draws every example without throwing", () => {
    for (const example of examples) {
      const { container, unmount } = render(<Table look="party" heading={example.heading} data={example.data} />);
      expect(container.querySelectorAll(".tb-seat")).toHaveLength(example.data.rows.length || 6);
      unmount();
    }
  });

  it("writes the headline and a group per status in the tally's order", () => {
    render(<Table look="track" heading="Team dinner" data={byName("typical")} />);
    expect(screen.getByText("5 in", { selector: ".tb-headline .rt-sr" })).toBeInTheDocument();
    const headings = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(headings).toEqual(["5 in", "1 maybe", "2 still to reply", "1 can't come"]);
  });

  it("makes everyone a button, with the status in its name", async () => {
    const onAction = vi.fn();
    render(<Table look="party" heading="Team dinner" data={byName("typical")} onAction={onAction} />);
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(9);
    const dev = screen.getByRole("button", { name: /Dev, Maybe/ });
    expect(dev).toHaveTextContent("Will confirm Friday");
    await userEvent.click(dev);
    expect(onAction).toHaveBeenCalledWith({ name: "open_item", itemId: "p4" });
  });

  it("keeps every person in the list at 24 people, and the seats out of the accessibility tree", () => {
    const { container } = render(<Table look="party" heading="Everyone" data={byName("full")} onAction={vi.fn()} />);
    expect(screen.getAllByRole("button")).toHaveLength(24);
    expect(container.querySelector(".tb-seats")).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelectorAll(".tb-seats button")).toHaveLength(0);
  });

  it("tells the four statuses apart by more than colour", () => {
    const { container } = render(<Table look="party" heading="" data={byName("typical")} onAction={vi.fn()} />);
    for (const status of ["in", "maybe", "waiting", "out"]) {
      expect(container.querySelector(`.tb-seat[data-status="${status}"]`)).not.toBeNull();
      // each group heading carries its own icon, and the chip names the status in words
      expect(container.querySelector(`.tb-group[data-status="${status}"] svg`)).not.toBeNull();
    }
    expect(screen.getByRole("button", { name: /Gus, Can't come/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Femi, No reply yet/ })).toBeInTheDocument();
  });

  it("draws plain chips, not buttons, when the page gave it no way to act (an archived space)", () => {
    const { container } = render(<Table look="party" heading="Team dinner" data={byName("typical")} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    const chips = container.querySelectorAll(".tb-chip");
    expect(chips).toHaveLength(9);
    for (const chip of chips) {
      expect(chip.tagName).toBe("DIV");
      expect(chip).toHaveAttribute("data-plain");
    }
    // the words are all still there: name, status in words, note
    expect(container.querySelector(".tb-groups")).toHaveTextContent(/Dev, Maybe/);
  });

  it("shows an empty table with a plain sentence and no buttons", () => {
    render(<Table look="track" heading="" data={byName("empty")} />);
    expect(screen.getByText("No one on the list yet")).toBeInTheDocument();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("handles one person", () => {
    const { container } = render(<Table look="track" heading="" data={byName("one")} onAction={vi.fn()} />);
    expect(container.querySelectorAll(".tb-seat")).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Ada, No reply yet/ })).toBeInTheDocument();
  });

  it("keeps the longest names, notes and scripts whole", () => {
    render(<Table look="party" heading="" data={byName("longest")} onAction={vi.fn()} />);
    expect(screen.getByRole("button", { name: /Alexandra Konstantinopoulou-Featherstonehaugh/ })).toHaveTextContent("six chairs");
    expect(screen.getByRole("button", { name: /李雷/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /محمد/ })).toBeInTheDocument();
    expect(screen.getByText("7 of 12 in, 2 not sure")).toBeInTheDocument();
  });

  it("draws the centre slot inside the table, before the headline", () => {
    const { container } = render(
      <Table look="party" heading="" data={byName("typical")} centre={<svg data-testid="art" />} />,
    );
    const surface = container.querySelector(".tb-surface") as HTMLElement;
    expect(within(surface).getByTestId("art")).toBeInTheDocument();
    expect(surface.firstElementChild?.className).toBe("tb-centre");
  });

  it("reads other statuses the tally left out", () => {
    const data = { ...byName("typical"), tally: [] };
    render(<Table look="party" heading="" data={data} />);
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Coming",
      "Maybe",
      "No reply yet",
      "Can't come",
    ]);
  });
});

describe("initialOf", () => {
  it("gives one mark for any script, emoji or accent", () => {
    expect(initialOf("priya")).toBe("P");
    expect(initialOf("Émile")).toBe("É");
    expect(initialOf("李雷")).toBe("李");
    expect(initialOf("محمد")).toBe("م");
    expect(initialOf("🧑‍🍳 Sam")).toBe("🧑‍🍳");
    expect(initialOf("(plus one)")).toBe("P");
    expect(initialOf("   ")).toBe("?");
  });
});

describe("seatSpots", () => {
  it("is empty for nobody and one seat at the top for one person", () => {
    expect(seatSpots(0)).toEqual([]);
    const [only] = seatSpots(1);
    expect(only.left).toBeCloseTo(50, 0);
    expect(only.top).toBeLessThan(15);
  });

  it("spaces seats evenly in real distance, so none overlap", () => {
    const aspect = 0.86;
    for (const count of [2, 5, 12, 24]) {
      const spots = seatSpots(count).map((s) => ({ x: s.left, y: s.top * aspect }));
      const gaps = spots.map((s, i) => {
        const next = spots[(i + 1) % count];
        return Math.hypot(next.x - s.x, next.y - s.y);
      });
      const seat = Math.min(12, 230 / count);
      expect(Math.min(...gaps)).toBeGreaterThanOrEqual(seat * 1.02);
      expect(Math.max(...gaps) - Math.min(...gaps)).toBeLessThan(Math.max(...gaps) * 0.25);
    }
  });

  it("keeps every seat inside the table box", () => {
    for (const spot of seatSpots(24)) {
      expect(spot.left).toBeGreaterThan(5);
      expect(spot.left).toBeLessThan(95);
      expect(spot.top).toBeGreaterThan(5);
      expect(spot.top).toBeLessThan(95);
    }
  });
});
