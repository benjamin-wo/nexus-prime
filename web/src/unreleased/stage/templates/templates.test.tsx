import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  AnchorBadge,
  DeepDiveReader,
  ItineraryTimeline,
  SideBySideComparison,
  TEMPLATES,
  VisualMoodboard,
} from "./index";
import {
  kyotoComparisonScreen,
  kyotoMoodboardScreen,
  kyotoReaderScreen,
  kyotoTimelineScreen,
} from "./fixtures";

const EMPTY = new Set<string>();

afterEach(() => {
  vi.useRealTimers();
});

describe("AnchorBadge", () => {
  it("renders normal, targeted, and changed (settling after 2s) states", () => {
    vi.useFakeTimers();

    const { rerender } = render(<AnchorBadge anchor="#2" />);
    const badge = screen.getByText("#2");
    expect(badge).toHaveAttribute("data-state", "normal");

    rerender(<AnchorBadge anchor="#2" targeted />);
    expect(badge).toHaveAttribute("data-state", "targeted");
    expect(badge).toHaveAttribute("data-targeted", "true");

    rerender(<AnchorBadge anchor="#2" changed />);
    expect(badge).toHaveAttribute("data-state", "changed");
    expect(badge).toHaveAttribute("data-changed", "true");

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(badge).toHaveAttribute("data-state", "normal");
  });
});

describe("TEMPLATES registry", () => {
  it("exposes all four template components", () => {
    expect(TEMPLATES.visual_moodboard).toBe(VisualMoodboard);
    expect(TEMPLATES.side_by_side_comparison).toBe(SideBySideComparison);
    expect(TEMPLATES.deep_dive_reader).toBe(DeepDiveReader);
    expect(TEMPLATES.itinerary_timeline).toBe(ItineraryTimeline);
  });
});

describe("VisualMoodboard", () => {
  it("renders Kyoto areas, anchors, earth fallback, targeted state, and dispatches select_anchor", () => {
    const onAction = vi.fn();
    render(
      <VisualMoodboard
        screen={kyotoMoodboardScreen}
        targeted={new Set(["#1", "#2"])}
        changed={EMPTY}
        onAction={onAction}
      />,
    );

    expect(screen.getByText("#1")).toHaveAttribute("data-state", "targeted");
    expect(screen.getByText("#2")).toHaveAttribute("data-state", "targeted");
    expect(screen.getByText("#3")).toHaveAttribute("data-state", "normal");
    expect(screen.getByText("#4")).toHaveAttribute("data-state", "normal");

    // Area 2 has image_url: null -> initials fallback on earth-hue block
    const okazakiBtn = screen.getByRole("button", { name: "Area 2, Okazaki" });
    expect(within(okazakiBtn).getByText("OK")).toBeInTheDocument();

    // Image load error also degrades gracefully to initials fallback
    const higashiyamaImg = screen.getByAltText("Higashiyama");
    fireEvent.error(higashiyamaImg);
    expect(screen.getByText("HI")).toBeInTheDocument();

    fireEvent.click(okazakiBtn);
    expect(onAction).toHaveBeenCalledWith({ action: "select_anchor", anchor: "#2" });
  });
});

describe("SideBySideComparison", () => {
  it("renders columns, highlights best_index cells, marks targeted anchor, and dispatches select_anchor", () => {
    const onAction = vi.fn();
    const { container } = render(
      <SideBySideComparison
        screen={kyotoComparisonScreen}
        targeted={new Set(["#2"])}
        changed={EMPTY}
        onAction={onAction}
      />,
    );

    expect(screen.getByText("#1")).toHaveAttribute("data-state", "normal");
    expect(screen.getByText("#2")).toHaveAttribute("data-state", "targeted");
    expect(screen.getByText("Quiet pick")).toBeInTheDocument();
    expect(screen.getByText("Transit to Kyoto Station")).toBeInTheDocument();

    const bestCells = container.querySelectorAll('[data-best="true"]');
    expect(bestCells).toHaveLength(3);
    expect(bestCells[0]).toHaveTextContent("18 min bus");
    expect(bestCells[1]).toHaveTextContent("Quiet until 9:30");

    fireEvent.click(screen.getByRole("button", { name: "Area 2, Okazaki" }));
    expect(onAction).toHaveBeenCalledWith({ action: "select_anchor", anchor: "#2" });
  });
});

describe("DeepDiveReader", () => {
  it("respects default_open, auto-opens and scrolls targeted section into view, and handles pin/unpin", () => {
    const onAction = vi.fn();
    const scrollIntoView = vi.fn();
    HTMLElement.prototype.scrollIntoView = scrollIntoView;

    const { rerender } = render(
      <DeepDiveReader
        screen={kyotoReaderScreen}
        targeted={EMPTY}
        changed={EMPTY}
        onAction={onAction}
      />,
    );

    expect(screen.getByText("Wikivoyage, Google Places")).toBeInTheDocument();
    // Section #1 is default_open: true, section #2 is default_open: false
    expect(screen.getByText(/Biwa Canal/)).toBeInTheDocument();
    expect(screen.queryByText(/Weekenders Coffee opens/)).not.toBeInTheDocument();

    // Targeting #2 auto-opens it, marks its badge targeted, and scrolls it into view
    rerender(
      <DeepDiveReader
        screen={kyotoReaderScreen}
        targeted={new Set(["#2"])}
        changed={EMPTY}
        onAction={onAction}
      />,
    );

    expect(screen.getByText("#2")).toHaveAttribute("data-state", "targeted");
    expect(screen.getByText(/Weekenders Coffee opens/)).toBeInTheDocument();
    expect(scrollIntoView).toHaveBeenCalled();

    // Pin toggle sends pin with anchor: null
    fireEvent.click(screen.getByRole("button", { name: "Pin Okazaki as basecamp" }));
    expect(onAction).toHaveBeenCalledWith({ action: "pin", anchor: null });

    // When already pinned, toggle sends unpin with anchor: null
    rerender(
      <DeepDiveReader
        screen={{
          ...kyotoReaderScreen,
          payload: { ...kyotoReaderScreen.payload, pinned: true },
        }}
        targeted={EMPTY}
        changed={EMPTY}
        onAction={onAction}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Pin Okazaki as basecamp/i }));
    expect(onAction).toHaveBeenLastCalledWith({ action: "unpin", anchor: null });
  });

  it("renders consecutive '- ' lines as a <ul> list, splits paragraphs on blank lines, and escapes HTML", () => {
    const readerWithBullets = {
      ...kyotoReaderScreen,
      payload: {
        ...kyotoReaderScreen.payload,
        sections: [
          {
            anchor_ref: "#1",
            heading: "Walkable before 8 am",
            summary: "Early highlights",
            body: [
              "Start along the canal:",
              "- Nanzen-ji grounds (Always open)",
              "- Philosopher's Path (<script>alert(1)</script>)",
              "",
              "Bring coins for <b>shrines</b>.",
            ].join("\n"),
            default_open: true,
          },
        ],
      },
    };

    const { container } = render(
      <DeepDiveReader screen={readerWithBullets} targeted={EMPTY} changed={EMPTY} onAction={vi.fn()} />,
    );

    const body = container.querySelector(".stage-reader-body")!;
    const paragraphs = body.querySelectorAll("p");
    expect(paragraphs).toHaveLength(2);
    expect(paragraphs[0]).toHaveTextContent("Start along the canal:");
    expect(paragraphs[1]).toHaveTextContent("Bring coins for <b>shrines</b>.");

    const lists = body.querySelectorAll("ul");
    expect(lists).toHaveLength(1);
    const items = within(lists[0]).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Nanzen-ji grounds (Always open)");
    expect(items[0].textContent).not.toMatch(/^-\s/);
    expect(items[1]).toHaveTextContent("Philosopher's Path (<script>alert(1)</script>)");

    // Raw HTML tags stay escaped as text nodes (no innerHTML).
    expect(body.querySelector("script")).toBeNull();
    expect(body.querySelector("b")).toBeNull();
  });
});

describe("ItineraryTimeline", () => {
  it("renders slots, transit pills, rain swap, fixed lock, issues, fix action, and tab switching", () => {
    const onAction = vi.fn();
    const { container } = render(
      <ItineraryTimeline
        screen={kyotoTimelineScreen}
        targeted={new Set(["#4"])}
        changed={new Set(["#5"])}
        onAction={onAction}
      />,
    );

    // Anchors and targeted state
    expect(screen.getByText("#1")).toBeInTheDocument();
    expect(screen.getByText("#4")).toHaveAttribute("data-state", "targeted");
    expect(screen.getByText("#5")).toHaveAttribute("data-state", "changed");

    // Transit pills, rain swap tag, fixed_start lock
    expect(screen.getByText("12 min walk")).toBeInTheDocument();
    expect(screen.getByText("38 min transit")).toBeInTheDocument();
    expect(screen.getByText(/Kyoto City KYOCERA Museum/)).toBeInTheDocument();
    expect(container.querySelector('[data-fixed="true"]')).toBeInTheDocument();

    // Amber issue pill and one-tap fix button
    expect(screen.getByText("38 min transit, tight for 12:00 lunch")).toBeInTheDocument();
    const fixButton = screen.getByRole("button", { name: /Shift to 12:45/i });
    fireEvent.click(fixButton);
    expect(onAction).toHaveBeenCalledWith({
      action: "apply_fix",
      payload: { day_key: "day_1", slot_id: "slot_lunch" },
    });

    // Day tab switch
    const day2Tab = screen.getByRole("tab", { name: /Day 2/i });
    fireEvent.click(day2Tab);
    expect(onAction).toHaveBeenCalledWith({
      action: "switch_tab",
      payload: { day_key: "day_2" },
    });

    // Tapping a slot selects its anchor
    fireEvent.click(screen.getByRole("button", { name: "Slot 4, Kiyomizu-dera" }));
    expect(onAction).toHaveBeenCalledWith({ action: "select_anchor", anchor: "#4" });
  });
});
