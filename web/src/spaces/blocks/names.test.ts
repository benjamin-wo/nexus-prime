import { describe, expect, it } from "vitest";

import { repeatsHeading } from "./names";

describe("repeatsHeading", () => {
  it("is true for the same name, whatever the case, spacing or punctuation", () => {
    expect(repeatsHeading("Push-ups", "Push-ups")).toBe(true);
    expect(repeatsHeading("push ups ", "Push-Ups")).toBe(true);
    expect(repeatsHeading("5 KM time", "5 km time")).toBe(true);
  });

  it("is false for a different name, or when one says more than the other", () => {
    expect(repeatsHeading("Spring 10K", "10 km time")).toBe(false);
    expect(repeatsHeading("Push-ups", "Strict push-ups, two-second pause")).toBe(false);
    expect(repeatsHeading("Laps", "Laps swum")).toBe(false);
  });

  it("leaves out what the block already shows: a race's distance and its times", () => {
    const shown = ["10 km", "time"];
    expect(repeatsHeading("10 km", "10 km time", shown)).toBe(true);
    expect(repeatsHeading("10 km time", "10 km time", shown)).toBe(true);
    expect(repeatsHeading("Park run", "5 km time", ["5 km", "time"])).toBe(false);
    expect(repeatsHeading("10 km", "Park run PB", shown)).toBe(false);
  });

  it("never drops a name when there is no heading", () => {
    expect(repeatsHeading("", "Push-ups")).toBe(false);
    expect(repeatsHeading("  ", "")).toBe(false);
  });
});
