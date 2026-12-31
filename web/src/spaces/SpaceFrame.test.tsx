import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { bandFor, countdownFor, daysBetween, type FrameBlock, SpaceFrame } from "./SpaceFrame";

let broken = true;
function Fragile() {
  if (broken) throw new Error("exploded");
  return <p>Fragile is fine</p>;
}

const block = (id: string, heading: string): FrameBlock => ({ id, heading, content: <p>{heading} body</p> });

beforeEach(() => {
  broken = true;
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});

describe("countdownFor", () => {
  it("counts calendar days, not 24-hour spans", () => {
    expect(daysBetween("2026-12-29", "2027-01-29")).toBe(31);
    expect(daysBetween("2026-03-28", "2026-03-30")).toBe(2); // across a clock change
  });

  it("says days left, Today and passed", () => {
    expect(countdownFor("2027-01-29", "2026-12-29")).toEqual({ kind: "days", figure: "31", label: "days left" });
    expect(countdownFor("2027-01-01", "2026-12-31")).toEqual({ kind: "days", figure: "1", label: "day left" });
    expect(countdownFor("2026-12-29", "2026-12-29")).toEqual({ kind: "today", figure: "Today", label: "" });
    expect(countdownFor("2026-12-28", "2026-12-29")).toEqual({ kind: "passed", figure: "Passed", label: "yesterday" });
    expect(countdownFor("2026-12-20", "2026-12-29")).toEqual({ kind: "passed", figure: "Passed", label: "9 days ago" });
  });

  it("has none without a usable date", () => {
    expect(countdownFor(null)).toBeNull();
    expect(countdownFor("soon", "2026-12-29")).toBeNull();
  });
});

describe("bandFor", () => {
  it("puts the first block in the hero and cycles the rest through bands 2 to 4", () => {
    expect([0, 1, 2, 3, 4, 5, 6].map(bandFor)).toEqual([1, 2, 3, 4, 2, 3, 4]);
  });
});

describe("SpaceFrame", () => {
  const blocks = [block("a", "Race"), block("b", "Push-ups"), block("c", "Sessions"), block("d", "Results"), block("e", "Notes")];

  it("sets the look and gives the title as the page's one h1, with a goal line", () => {
    const { container } = render(
      <SpaceFrame look="track" title="Fitness test" goal="Run 2.4 km in 14:50" blocks={blocks} />,
    );
    expect(container.querySelector("[data-look]")).toHaveAttribute("data-look", "track");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Fitness test" })).toBeInTheDocument();
    expect(screen.getByText("Run 2.4 km in 14:50")).toBeInTheDocument();
  });

  it("draws the countdown as one readable phrase", () => {
    render(<SpaceFrame look="party" title="Party" goalDate="2027-01-29" today="2026-12-29" blocks={[]} />);
    expect(screen.getByText(/days left/).closest("p")).toHaveTextContent("31 days left");
  });

  it("puts the first block in the hero band and cycles the others", () => {
    const { container } = render(<SpaceFrame look="track" title="T" blocks={blocks} />);
    const bands = [...container.querySelectorAll("[data-band]")].map((b) => b.getAttribute("data-band"));
    expect(bands).toEqual(["1", "2", "3", "4", "2"]);
    const hero = container.querySelector('[data-band="1"]') as HTMLElement;
    expect(within(hero).getByText("Race body")).toBeInTheDocument();
    expect(within(hero).getByRole("heading", { level: 1 })).toBeInTheDocument();
  });

  it("gives each block a real heading and names its region by it", () => {
    render(<SpaceFrame look="track" title="T" blocks={blocks} />);
    const regions = screen.getAllByRole("region");
    expect(regions.map((r) => r.getAttribute("aria-labelledby")).every(Boolean)).toBe(true);
    expect(screen.getByRole("region", { name: "Push-ups" })).toHaveTextContent("Push-ups body");
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(
      blocks.map((b) => b.heading),
    );
  });

  it("holds the action row in the hero band", () => {
    const { container } = render(
      <SpaceFrame look="track" title="T" blocks={blocks} actions={<button type="button">Log a run</button>} />,
    );
    const hero = container.querySelector('[data-band="1"]') as HTMLElement;
    expect(within(within(hero).getByRole("group", { name: "Actions" })).getByRole("button", { name: "Log a run" })).toBeInTheDocument();
  });

  it("leaves the other blocks standing when one fails, and lets it try again", () => {
    const list: FrameBlock[] = [
      block("a", "First"),
      { id: "b", heading: "Second", content: <Fragile /> },
      block("c", "Third"),
    ];
    render(<SpaceFrame look="party" title="T" blocks={list} />);
    expect(screen.getByText("First body")).toBeInTheDocument();
    expect(screen.getByText("Third body")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Second" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Second could not be shown.");
    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText("Fragile is fine")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("draws a failing hero block without losing the title", () => {
    render(<SpaceFrame look="track" title="Still here" blocks={[{ id: "a", heading: "Race", content: <Fragile /> }]} />);
    expect(screen.getByRole("heading", { level: 1, name: "Still here" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  it("draws just the title with no blocks", () => {
    render(<SpaceFrame look="track" title="Empty" blocks={[]} />);
    expect(screen.getByRole("heading", { level: 1, name: "Empty" })).toBeInTheDocument();
    expect(screen.queryAllByRole("region")).toHaveLength(0);
  });
});

describe("SpaceFrame: pace and finish", () => {
  it("draws the pace under the goal line, in the head", () => {
    render(<SpaceFrame look="track" title="Reading" goal="20 January" pace="At this pace you reach 12 around 9 Jan." blocks={[]} />);
    const pace = screen.getByText("At this pace you reach 12 around 9 Jan.");
    expect(pace.closest("header")).toContainElement(screen.getByRole("heading", { level: 1 }));
  });

  it("draws the finish in the hero before the first block, and keeps the countdown until the day has passed", () => {
    const node = <p>The finish</p>;
    const { rerender, container } = render(
      <SpaceFrame look="track" title="Reading" goalDate="2027-01-20" today="2026-12-28" blocks={[block("a", "Books")]} finish={{ state: "reached", node }} />,
    );
    const hero = container.querySelector(".space-hero")!;
    expect(hero).toHaveAttribute("data-finish", "reached");
    expect(within(hero as HTMLElement).getByText("The finish")).toBeInTheDocument();
    expect(screen.getByText(/days left/)).toBeInTheDocument();
    expect(screen.getByText("The finish").compareDocumentPosition(screen.getByRole("heading", { level: 2, name: "Books" }))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    rerender(<SpaceFrame look="track" title="Reading" goalDate="2026-12-20" today="2026-12-28" blocks={[]} finish={{ state: "reached", node }} />);
    expect(screen.queryByText(/Passed/)).toBeNull();
    rerender(<SpaceFrame look="track" title="Reading" goalDate="2026-12-20" today="2026-12-28" blocks={[]} finish={{ state: "passed", node }} />);
    expect(screen.getByText(/Passed/).closest("p")).toHaveTextContent("Passed 8 days ago");
    expect(container.querySelector(".space-hero")).toHaveAttribute("data-finish", "passed");
    rerender(<SpaceFrame look="track" title="Reading" blocks={[]} />);
    expect(container.querySelector(".space-hero")).not.toHaveAttribute("data-finish");
  });
});
