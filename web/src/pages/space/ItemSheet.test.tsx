import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { SpaceDetail, SpaceItemJson } from "../../api/spaces";
import type { Submit } from "./fields";
import { ItemSheet } from "./ItemSheet";

/** The result form's running summary, its one-tap date, "Save and add another", and the choices behind them
 * (plan step "logging a result takes as few taps as possible"). Invented data throughout. */

const item = (id: string, data: SpaceItemJson["data"]): SpaceItemJson => ({ id, kind: data.kind, data });

const TODAY = "2026-12-29";
const YESTERDAY = "2026-12-28";

function space(items: SpaceItemJson[]): SpaceDetail {
  return {
    id: "s1",
    title: "Reading",
    look: "track",
    goal_date: null,
    goal_text: null,
    status: "active",
    updated_at: `${TODAY}T00:00:00Z`,
    version: 1,
    today: TODAY,
    budget: null,
    tracks_body: false,
    blocks: [],
    plans: {},
    pace: null,
    finish: null,
    items,
  };
}

/** A submit stub that resolves to null (saved) unless told otherwise, and records every call with its opts. */
function stubSubmit(result: string | null = null) {
  const calls: Array<{ request: Parameters<Submit>[0]; opts?: { keepOpen?: boolean } }> = [];
  const submit = vi.fn(async (request: Parameters<Submit>[0], opts?: { keepOpen?: boolean }) => {
    calls.push({ request, opts });
    return result;
  }) as unknown as Submit;
  return { submit, calls };
}

const booksMeasure = item("m1", { kind: "measure", label: "Books read", unit: "count", better: "higher", target: "12", distance_m: null, currency: null, adds_up: true, unit_label: null });
const weightMeasure = item("m2", { kind: "measure", label: "Weight", unit: "number", better: null, target: null, distance_m: null, currency: null, adds_up: false, unit_label: "kg" });
const emptyMeasure = item("m3", { kind: "measure", label: "Mood", unit: "number", better: "higher", target: null, distance_m: null, currency: null, adds_up: false, unit_label: null });
const r1 = item("r1", { kind: "result", measure_id: "m1", value: "7", on: "2026-12-20" });
const r2 = item("r2", { kind: "result", measure_id: "m1", value: "2", on: "2026-12-27" });
const rw = item("rw", { kind: "result", measure_id: "m2", value: "68.5", on: "2026-12-20" });
const task = item("t1", { kind: "task", title: "Buy flowers", due: "2027-01-10", done: false });

describe("the summary shown while logging a result", () => {
  it("shows the last result and the running total for a count that adds up", () => {
    render(<ItemSheet space={space([booksMeasure, r1, r2])} target={{ mode: "log", measureId: "m1" }} home="SGD" onClose={() => {}} submit={stubSubmit().submit} />);
    expect(screen.getByText(/Last 2,.*· Total 9/)).toBeInTheDocument();
  });

  it("shows only the last result for a number with no direction", () => {
    render(<ItemSheet space={space([weightMeasure, rw])} target={{ mode: "log", measureId: "m2" }} home="SGD" onClose={() => {}} submit={stubSubmit().submit} />);
    expect(screen.getByText(/^Last 68\.5 kg,/)).toBeInTheDocument();
    expect(screen.queryByText(/Best|Total/)).not.toBeInTheDocument();
  });

  it("shows nothing when the measure has no results yet", () => {
    render(<ItemSheet space={space([emptyMeasure])} target={{ mode: "log", measureId: "m3" }} home="SGD" onClose={() => {}} submit={stubSubmit().submit} />);
    expect(screen.queryByText(/^Last /)).not.toBeInTheDocument();
  });
});

describe("the date while logging a result", () => {
  it("starts on Today, and a tap on Yesterday sends that date", async () => {
    const { submit, calls } = stubSubmit();
    render(<ItemSheet space={space([booksMeasure, r1, r2])} target={{ mode: "log", measureId: "m1" }} home="SGD" onClose={() => {}} submit={submit} />);
    expect(screen.getByRole("radio", { name: "Today" })).toHaveAttribute("aria-checked", "true");
    expect(document.querySelector('input[type="date"]')).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Books read: how many/i), "4");
    await userEvent.click(screen.getByRole("radio", { name: "Yesterday" }));
    await userEvent.click(screen.getByRole("button", { name: "Log result" }));
    expect(calls).toHaveLength(1);
    expect(calls[0].request.key).toContain(`"on":"${YESTERDAY}"`);
  });

  it("shows a date field only once 'A date' is chosen", async () => {
    render(<ItemSheet space={space([booksMeasure, r1, r2])} target={{ mode: "log", measureId: "m1" }} home="SGD" onClose={() => {}} submit={stubSubmit().submit} />);
    expect(document.querySelector('input[type="date"]')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "A date" }));
    expect(document.querySelector('input[type="date"]')).toBeInTheDocument();
  });
});

describe("Save and add another", () => {
  it("is offered when adding a task, person, cost, note or result, never while editing or on the measure form", () => {
    const { submit } = stubSubmit();
    const cases: Array<[Parameters<typeof ItemSheet>[0]["target"], SpaceItemJson[]]> = [
      [{ mode: "add", kind: "task" }, [task]],
      [{ mode: "add", kind: "person" }, []],
      [{ mode: "add", kind: "cost" }, []],
      [{ mode: "add", kind: "note" }, []],
      [{ mode: "log", measureId: "m1" }, [booksMeasure]],
    ];
    for (const [target, items] of cases) {
      const { unmount } = render(<ItemSheet space={space(items)} target={target} home="SGD" onClose={() => {}} submit={submit} />);
      expect(screen.getByRole("button", { name: "Save and add another" })).toBeInTheDocument();
      unmount();
    }
    const { unmount: unmountMeasure } = render(<ItemSheet space={space([])} target={{ mode: "add", kind: "measure" }} home="SGD" onClose={() => {}} submit={submit} />);
    expect(screen.queryByRole("button", { name: "Save and add another" })).not.toBeInTheDocument();
    unmountMeasure();
    const { unmount: unmountEdit } = render(<ItemSheet space={space([task])} target={{ mode: "edit", itemId: "t1" }} home="SGD" onClose={() => {}} submit={submit} />);
    expect(screen.queryByRole("button", { name: "Save and add another" })).not.toBeInTheDocument();
    unmountEdit();
  });

  it("saves with keepOpen, clears the form, keeps the measure and date, and puts the cursor back", async () => {
    const { submit, calls } = stubSubmit();
    render(<ItemSheet space={space([booksMeasure, r1, r2])} target={{ mode: "log", measureId: "m1" }} home="SGD" onClose={() => {}} submit={submit} />);
    const value = screen.getByLabelText(/Books read: how many/i);
    await userEvent.type(value, "3");
    await userEvent.click(screen.getByRole("button", { name: "Save and add another" }));
    expect(calls).toHaveLength(1);
    expect(calls[0].opts).toEqual({ keepOpen: true });
    expect(await screen.findByText("Saved 3.")).toBeInTheDocument();
    expect(value).toHaveValue("");
    expect(screen.getByRole("radio", { name: "Today" })).toHaveAttribute("aria-checked", "true");
    await waitFor(() => expect(value).toHaveFocus());
  });

  it("typing the same value twice on purpose sends two separate requests", async () => {
    const { submit, calls } = stubSubmit();
    render(<ItemSheet space={space([booksMeasure, r1, r2])} target={{ mode: "log", measureId: "m1" }} home="SGD" onClose={() => {}} submit={submit} />);
    const value = screen.getByLabelText(/Books read: how many/i);
    await userEvent.type(value, "5");
    await userEvent.click(screen.getByRole("button", { name: "Save and add another" }));
    await screen.findByText("Saved 5.");
    await userEvent.type(value, "5");
    await userEvent.click(screen.getByRole("button", { name: "Log result" }));
    expect(calls).toHaveLength(2);
    expect(calls[1].opts).toBeUndefined();
  });

  it("stays on the form and keeps what was typed when the save is refused", async () => {
    const { submit } = stubSubmit("That number looked wrong.");
    render(<ItemSheet space={space([booksMeasure, r1, r2])} target={{ mode: "log", measureId: "m1" }} home="SGD" onClose={() => {}} submit={submit} />);
    const value = screen.getByLabelText(/Books read: how many/i);
    await userEvent.type(value, "9");
    await userEvent.click(screen.getByRole("button", { name: "Save and add another" }));
    expect(await screen.findByText("That number looked wrong.")).toBeInTheDocument();
    expect(value).toHaveValue("9");
  });
});
