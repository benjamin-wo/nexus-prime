import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { type SpaceDetail, type SpaceItemJson, spacesApi } from "../../api/spaces";
import type { PlanPay } from "../../spaces/types";
import { ItemSheet } from "./ItemSheet";

/** The sheet of a planned cost that has payments (invented data): the payments the server listed, its Fully paid
 * switch, and what deleting it says. */

const fig = (text: string, value: number) => ({ text, value });
const cost = (id: string, data: Partial<Extract<SpaceItemJson["data"], { kind: "cost" }>>): SpaceItemJson => ({
  id,
  kind: "cost",
  data: { kind: "cost", label: "Cabinet maker", amount: "8000.0000", currency: "SGD", linked: false, transaction_id: null, pays: null, settled: false, ...data },
});

const PAY: PlanPay = {
  planned: fig("8,000.00 SGD", 8000),
  counts: fig("8,000.00 SGD", 8000),
  paid: fig("800.00 SGD", 800),
  toPay: fig("7,200.00 SGD", 7200),
  words: "800.00 SGD paid, 7,200.00 SGD to pay",
  payments: [{ itemId: "p1", label: "Deposit", dateText: "Mon 28 Dec", amount: fig("800.00 SGD", 800) }],
  unavailable: [{ itemId: "p2", label: "Old receipt", reason: "removed from your ledger" }],
};

function space(plans: Record<string, PlanPay>): SpaceDetail {
  return {
    id: "s1",
    title: "Kitchen",
    look: "track",
    goal_date: null,
    goal_text: null,
    status: "active",
    updated_at: "2026-12-29T00:00:00Z",
    version: 3,
    today: "2026-12-29",
    budget: null,
    tracks_body: false,
    blocks: [],
    plans,
    pace: null,
    finish: null,
    items: [cost("c1", {}), cost("p1", { label: "Deposit", amount: null, currency: null, linked: true, transaction_id: "t1", pays: "c1" })],
  };
}

function open(itemId: string, plans: Record<string, PlanPay> = { c1: PAY }) {
  const submit = vi.fn(async (request: { send: (op: string) => Promise<unknown> }) => {
    void request;
    return null;
  });
  render(<ItemSheet space={space(plans)} target={{ mode: "edit", itemId }} home="SGD" onClose={() => {}} submit={submit as never} />);
  return submit;
}

describe("the sheet of a planned cost that has payments", () => {
  it("lists the payments with their day and amount, in the server's words", () => {
    open("c1");
    const list = screen.getByRole("region", { name: "Payments" });
    expect(within(list).getByText("800.00 SGD paid, 7,200.00 SGD to pay")).toBeInTheDocument();
    const row = within(list).getByText("Deposit").closest("li")!;
    expect(row).toHaveTextContent("Mon 28 Dec");
    expect(row).toHaveTextContent("800.00 SGD");
    expect(list).toHaveTextContent("Not counted: Old receipt, removed from your ledger");
  });

  it("has a Fully paid switch that saves settled, and nothing else, as the one change", async () => {
    const changeItem = vi.spyOn(spacesApi, "changeItem").mockResolvedValue({} as never);
    const submit = open("c1");
    const switchEl = screen.getByRole("switch", { name: "Fully paid" });
    expect(switchEl).not.toBeChecked();
    await userEvent.click(switchEl);
    expect(switchEl).toBeChecked();
    expect(screen.getByText(/Counts what was paid, 800.00 SGD, not the 8,000.00 SGD planned/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(submit).toHaveBeenCalledTimes(1);
    await submit.mock.calls[0][0].send("op-1");
    expect(changeItem).toHaveBeenCalledWith("s1", "op-1", "c1", { settled: true });
    changeItem.mockRestore();
  });

  it("shows a plan nobody has paid towards as before, with no payments section", () => {
    open("c1", {});
    expect(screen.queryByRole("region", { name: "Payments" })).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.getByLabelText("Amount")).toHaveValue("8000");
  });

  it("says a payment is towards its plan, and that its amount is the ledger's", () => {
    open("p1");
    expect(screen.getByText(/It is a payment towards Cabinet maker/)).toBeInTheDocument();
    expect(screen.queryByRole("switch")).toBeNull();
  });

  it("says when deleting the plan that its payments stay", async () => {
    open("c1");
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByText(/Its payment stays as spent cost\. Undo brings it back\./)).toBeInTheDocument();
  });
});
