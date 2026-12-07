import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { NoPhotoCover } from "./TripBits";

const stop = (name: string, i: number) => ({ name, start: `2026-01-0${i + 1}`, end: `2026-01-0${i + 2}` });

describe("NoPhotoCover", () => {
  it("is hidden from screen readers and draws the name with no stops", () => {
    const { container } = render(<NoPhotoCover destination="Japan" stops={[]} />);
    const cover = container.querySelector(".trip-cover");
    expect(cover).toHaveAttribute("aria-hidden", "true");
    expect(cover).toHaveTextContent("Japan");
    expect(container.querySelector(".trip-cover-route")).toBeNull();
  });

  it("draws one dot and no hairline for one stop", () => {
    const { container } = render(<NoPhotoCover destination="Japan" stops={[stop("Tokyo", 0)]} />);
    expect(container.querySelectorAll(".trip-cover-dot")).toHaveLength(1);
    expect(container.querySelectorAll(".trip-cover-link")).toHaveLength(0);
  });

  it("joins stops in order and counts the ones past the fourth", () => {
    const stops = ["A", "B", "C", "D", "E", "F"].map(stop);
    const { container } = render(<NoPhotoCover destination="Japan" stops={stops} />);
    expect([...container.querySelectorAll(".trip-cover-label")].map((n) => n.textContent)).toEqual(["A", "B", "C", "D"]);
    expect(container.querySelectorAll(".trip-cover-link")).toHaveLength(3);
    expect(container.querySelector(".trip-cover-more")).toHaveTextContent("+2");
  });

  it("leaves the name out when asked, even with no stops", () => {
    const withStops = render(<NoPhotoCover destination="Japan" stops={[stop("Tokyo", 0)]} name={false} />);
    expect(withStops.container.querySelector(".trip-cover-name")).toBeNull();
    const none = render(<NoPhotoCover destination="Japan" stops={[]} name={false} />);
    expect(none.container.querySelector(".trip-cover-name")).toBeNull();
  });
});
