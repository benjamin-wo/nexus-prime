import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Layers } from "./Layers";
import { examples } from "./layers.examples";

const byName = (name: string) => {
  const found = examples.find((e) => e.name === name);
  if (!found) throw new Error(name);
  return found.data;
};

describe("Layers", () => {
  it("draws every example without throwing", () => {
    for (const example of examples) {
      const { unmount } = render(<Layers look="track" heading={example.heading} data={example.data} />);
      unmount();
    }
  });

  it("says what is left in words, with the total and the budget", () => {
    render(<Layers look="party" heading="" data={byName("typical")} />);
    expect(screen.getByText("$3,400", { selector: ".ly-fig .rt-sr" })).toBeInTheDocument();
    expect(screen.getByText("left to spend")).toBeInTheDocument();
    expect(screen.getByText("$8,600 in costs · $12,000 budget")).toBeInTheDocument();
  });

  it("names every cost with its amount and says planned or spent in words", () => {
    render(<Layers look="party" heading="" data={byName("typical")} onAction={vi.fn()} />);
    const list = screen.getByRole("list", { name: "Costs" });
    const cabinets = screen.getByRole("button", { name: /Cabinets/ });
    expect(cabinets).toHaveTextContent("$4,800");
    expect(cabinets).toHaveTextContent("Spent");
    expect(screen.getByRole("button", { name: /Worktop/ })).toHaveTextContent("Planned");
    expect(list.querySelectorAll("li")).toHaveLength(6); // five costs and the dashed "left" layer
  });

  it("draws plain rows, not buttons, when the page gave it no way to act (an archived space)", () => {
    const { container } = render(<Layers look="party" heading="" data={byName("typical")} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    const list = screen.getByRole("list", { name: "Costs" });
    expect(list.querySelectorAll("button, a, [tabindex], [role=button]")).toHaveLength(0);
    // the words are all still there, in the same place
    expect(list).toHaveTextContent("Cabinets");
    expect(list).toHaveTextContent("$4,800");
    expect(list).toHaveTextContent("Spent");
    expect(container.querySelectorAll("div.ly-fill").length).toBeGreaterThanOrEqual(5);
  });

  it("hides the dashed left layer from assistive tech, because the summary says it", () => {
    const { container } = render(<Layers look="party" heading="" data={byName("typical")} />);
    const left = container.querySelector('[data-kind="left"]');
    expect(left).toHaveAttribute("aria-hidden", "true");
  });

  it("opens a single cost and nothing for Other", async () => {
    const onAction = vi.fn();
    render(<Layers look="party" heading="" data={byName("full")} onAction={onAction} />);
    await userEvent.click(screen.getByRole("button", { name: /Tiles/ }));
    expect(onAction).toHaveBeenCalledWith({ name: "open_item", itemId: "c4" });
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(9);
    expect(screen.getByText("Other: bin bags, tape")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Other/ })).toBeNull();
    expect(screen.getByText("Several costs, not all spent")).toBeInTheDocument();
  });

  it("says it is over budget in words and shows the amount over", () => {
    const { container } = render(<Layers look="track" heading="" data={byName("over budget")} />);
    expect(screen.getByText("over budget")).toBeInTheDocument();
    expect(screen.getByText("$220", { selector: ".ly-fig .rt-sr" })).toBeInTheDocument();
    expect(container.querySelector('[data-kind="over"]')).not.toBeNull();
    expect(container.querySelector('[data-kind="left"]')).toBeNull();
  });

  it("works with no budget", () => {
    const { container } = render(<Layers look="track" heading="" data={byName("no budget")} />);
    expect(screen.getByText("No budget set")).toBeInTheDocument();
    expect(screen.getByText("in costs")).toBeInTheDocument();
    expect(container.querySelector('[data-kind="left"]')).toBeNull();
  });

  it("shows a designed empty state, with and without a budget", () => {
    const { container, unmount } = render(<Layers look="track" heading="" data={byName("empty")} />);
    expect(screen.getByText("No costs yet")).toBeInTheDocument();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(container.querySelector(".ly")).toHaveAttribute("data-state", "empty");
    unmount();
    render(<Layers look="track" heading="" data={byName("empty with budget")} />);
    expect(screen.getByText("Nothing counted yet · $12,000 budget")).toBeInTheDocument();
    expect(screen.getByText("left to spend")).toBeInTheDocument();
  });

  it("sizes layers by their share but never drops one below readable", () => {
    const { container } = render(<Layers look="track" heading="" data={byName("one huge, many tiny")} />);
    const grows = Array.from(container.querySelectorAll<HTMLElement>(".ly-layer")).map((el) => Number(el.style.flexGrow));
    expect(grows[0]).toBeGreaterThan(0.9);
    expect(Math.min(...grows)).toBeGreaterThan(0);
  });

  it("keeps long labels and big amounts as real text", () => {
    render(<Layers look="track" heading="" data={byName("longest")} />);
    expect(screen.getByText(/Extraordinarily long supplier name/)).toBeInTheDocument();
    expect(screen.getByText("$128,400.00")).toBeInTheDocument();
    expect(screen.getByText("$10,000.00", { selector: ".ly-fig .rt-sr" })).toBeInTheDocument();
  });
});

describe("Layers costs that were not counted", () => {
  it("names each one in one plain line under the stack, with its reason", () => {
    const { container } = render(<Layers look="track" heading="" data={byName("some not counted")} />);
    const line = container.querySelector(".ly-skipped");
    expect(line).not.toBeNull();
    expect(line?.textContent).toContain("Not counted:");
    expect(line?.textContent).toContain("Venue deposit, removed from your ledger");
    expect(line?.textContent).toContain("in EUR, not USD");
    expect(container.querySelector(".ly-stack")?.nextElementSibling).toBe(line);
  });

  it("shows no line when everything was counted", () => {
    const { container } = render(<Layers look="track" heading="" data={byName("one")} />);
    expect(container.querySelector(".ly-skipped")).toBeNull();
    expect(screen.queryByText(/Not counted/)).not.toBeInTheDocument();
  });

  it("with nothing counted says so and still names what was left out", () => {
    render(<Layers look="track" heading="" data={byName("none counted")} />);
    expect(screen.getByText("Nothing yet", { selector: ".ly-fig .rt-sr" })).toBeInTheDocument();
    expect(screen.getByText("No costs counted yet")).toBeInTheDocument();
    expect(screen.getByText(/Deposit, removed from your ledger/)).toBeInTheDocument();
  });

  it("reads Nothing yet, not a zero amount, for a new space", () => {
    render(<Layers look="track" heading="" data={byName("empty")} />);
    expect(screen.getByText("Nothing yet", { selector: ".ly-fig .rt-sr" })).toBeInTheDocument();
    expect(screen.queryByText("$0")).not.toBeInTheDocument();
  });
});

describe("Layers a plan and its payments", () => {
  it("draws a part-paid plan as one layer of two parts: the paid part solid, the rest still to pay", () => {
    const { container } = render(<Layers look="track" heading="" data={byName("part paid")} onAction={vi.fn()} />);
    const quote = screen.getByRole("button", { name: /Cabinet maker's quote/ });
    expect(quote).toHaveTextContent("Paid");
    expect(quote).toHaveTextContent("$800");
    expect(quote).toHaveTextContent("To pay");
    expect(quote).toHaveTextContent("$7,200");
    expect(quote).toHaveTextContent("of $8,000");
    // the server's words are there for a screen reader, whole
    expect(quote).toHaveTextContent("$800 paid, $7,200 to pay");
    const layer = quote.closest("li");
    expect(layer).toHaveAttribute("data-kind", "split");
    const parts = layer?.querySelectorAll<HTMLElement>(".ly-part") ?? [];
    expect(parts).toHaveLength(2);
    expect(Number(parts[0].style.flexGrow)).toBeCloseTo(0.1);
    expect(Number(parts[1].style.flexGrow)).toBeCloseTo(0.9);
    expect(container.querySelectorAll('[data-kind="split"]')).toHaveLength(2); // the quote and the groceries
  });

  it("says paid in full in the server's words, as one solid layer", () => {
    render(<Layers look="track" heading="" data={byName("part paid")} onAction={vi.fn()} />);
    const worktop = screen.getByRole("button", { name: /Worktop/ });
    expect(worktop).toHaveTextContent("paid in full");
    expect(worktop.closest("li")).toHaveAttribute("data-kind", "spent");
  });

  it("opens the plan, not a payment, when it is tapped", async () => {
    const onAction = vi.fn();
    render(<Layers look="track" heading="" data={byName("part paid")} onAction={onAction} />);
    await userEvent.click(screen.getByRole("button", { name: /Cabinet maker's quote/ }));
    expect(onAction).toHaveBeenCalledWith({ name: "open_item", itemId: "c1" });
  });

  it("puts what is paid and what is still to pay in the headline, only when something has payments", () => {
    const first = render(<Layers look="track" heading="" data={byName("part paid")} />);
    expect(screen.getByText("$1,662 paid · $7,638 to pay")).toBeInTheDocument();
    expect(screen.getByText("$9,300 in costs · $12,000 budget")).toBeInTheDocument();
    first.unmount();
    for (const name of ["typical", "no budget", "empty"]) {
      const { unmount } = render(<Layers look="track" heading="" data={byName(name)} />);
      expect(screen.queryByText(/ paid · /)).not.toBeInTheDocument();
      unmount();
    }
  });

  it("keeps a long name whole and still names what could not be counted", () => {
    render(<Layers look="track" heading="" data={byName("part paid")} onAction={vi.fn()} />);
    expect(screen.getByText(/Cabinet maker's quote for the units, the doors and the fitting/)).toBeInTheDocument();
    expect(screen.getByText(/Deposit, removed from your ledger/)).toBeInTheDocument();
  });
});
