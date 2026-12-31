import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { SpaceFinish } from "../../api/spaces";
import { Finish } from "./Finish";

const REACHED: SpaceFinish = { state: "reached", title: "Target reached on Tue 5 Jan", recap: null, ask: false, measure_id: "m1" };
const PASSED: SpaceFinish = { state: "passed", title: "The date has passed", recap: "8 of 9 tasks done; 940.00 of 1,000.00 SGD spent.", ask: true, measure_id: null };

function show(finish: SpaceFinish, extra: { look?: "track" | "party"; disabled?: boolean } = {}) {
  const on = { onNewTarget: vi.fn(), onAsk: vi.fn(), onArchive: vi.fn() };
  const view = render(<Finish finish={finish} look={extra.look ?? "track"} disabled={extra.disabled} {...on} />);
  return { ...on, ...view };
}

describe("Finish", () => {
  it("names the section by its title and calls back with the measure for a new target", async () => {
    const { onNewTarget, onAsk, onArchive } = show(REACHED);
    expect(screen.getByRole("region", { name: "Target reached on Tue 5 Jan" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Set a new target" }));
    expect(onNewTarget).toHaveBeenCalledWith("m1");
    await userEvent.click(screen.getByRole("button", { name: "Archive" }));
    expect(onArchive).toHaveBeenCalledTimes(1);
    expect(onAsk).not.toHaveBeenCalled();
  });

  it("has no new-target button when the server named no measure", () => {
    show({ ...REACHED, measure_id: null });
    expect(screen.queryByRole("button", { name: "Set a new target" })).toBeNull();
    expect(screen.getByRole("button", { name: "Archive" })).toBeInTheDocument();
  });

  it("draws each look's own strip, hidden from screen readers, and nothing for a passed date", () => {
    const track = show(REACHED);
    expect(track.container.querySelector("svg[data-art='chequer'][aria-hidden='true']")).not.toBeNull();
    track.unmount();
    const party = show(REACHED, { look: "party" });
    expect(party.container.querySelector("svg[data-art='bunting'][aria-hidden='true']")).not.toBeNull();
    party.unmount();
    expect(show(PASSED).container.querySelector("svg")).toBeNull();
  });

  it("asks the question and keeps to facts: the recap is the server's line, word for word", async () => {
    const { onAsk } = show(PASSED);
    expect(screen.getByText("8 of 9 tasks done; 940.00 of 1,000.00 SGD spent.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "How did it go?" }));
    expect(onAsk).toHaveBeenCalledTimes(1);
  });

  it("stops asking once the server says it has been answered", () => {
    show({ ...PASSED, ask: false });
    expect(screen.queryByRole("button", { name: "How did it go?" })).toBeNull();
  });

  it("disables its buttons while offline", () => {
    show(PASSED, { disabled: true });
    expect(screen.getByRole("button", { name: "How did it go?" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Archive" })).toBeDisabled();
  });
});
