import { describe, expect, it } from "vitest";

import type { MealItem } from "./bodyApi";
import { editedInput, setFigure, setGrams, startEdit, valid } from "./estimateEdit";
import { ESTIMATE_DISCLAIMER } from "./estimateNote";

const item: MealItem = {
  id: "i1",
  food_id: null,
  source_detail: "ai_estimate",
  name: "Laksa",
  grams: "400",
  label: "1 bowl",
  kind: "ai_estimate",
  cooking: null,
  note: null,
  nutrients: { kcal: "600", protein_g: "25", carbs_g: "70", fat_g: "25", fibre_g: null },
};

describe("editing the figures of an estimated item", () => {
  it("is only for the assistant's estimate or the user's own dish, with figures to show", () => {
    expect(startEdit(item)).not.toBeNull();
    expect(startEdit({ ...item, source_detail: "user" })).not.toBeNull();
    expect(startEdit({ ...item, source_detail: "db", food_id: "rice-1" })).toBeNull();
    expect(startEdit({ ...item, nutrients: null })).toBeNull(); // numbers-free mode
  });

  it("rescales the figures from per 100 g when the grams change", () => {
    const e = startEdit(item)!;
    expect(e.per100.kcal).toBe(150);
    const bigger = setGrams(e, "600");
    expect(bigger.figures).toEqual({ grams: "600", kcal: "900", protein_g: "37.5", carbs_g: "105", fat_g: "37.5" });
    // Back to the first weight: the same figures again, not drift from rounding.
    expect(setGrams(bigger, "400").figures.kcal).toBe("600");
    // While the weight isn't a number the figures stay.
    expect(setGrams(e, "").figures.kcal).toBe("600");
  });

  it("changes what the item is made of when a figure is typed over", () => {
    const e = setFigure(startEdit(item)!, "kcal", "500");
    expect(e.per100.kcal).toBe(125);
    expect(setGrams(e, "800").figures.kcal).toBe("1000");
  });

  it("sends the item with its id, its own figures and a label that follows a new weight", () => {
    const e = setGrams(startEdit(item)!, "200");
    expect(editedInput(item, e)).toMatchObject({
      id: "i1",
      food_id: null,
      name: "Laksa",
      grams: "200",
      label: "200 g",
      source_detail: "ai_estimate",
      estimate: { kcal: "300", protein_g: "12.5", carbs_g: "35", fat_g: "12.5" },
    });
    expect(editedInput(item, startEdit(item)!).label).toBe("1 bowl");
    expect(editedInput({ ...item, source_detail: "user" }, startEdit(item)!).source_detail).toBe("user");
  });

  it("is valid only with a weight and figures the server will take", () => {
    const e = startEdit(item)!;
    expect(valid(e)).toBe(true);
    expect(valid(setGrams(e, "0"))).toBe(false);
    expect(valid(setFigure(e, "kcal", ""))).toBe(false);
    expect(valid(setFigure(e, "fat_g", ""))).toBe(false);
  });

  it("says the disclaimer in one fixed sentence", () => {
    expect(ESTIMATE_DISCLAIMER).toBe("Estimates by Nexus's AI. They may not be accurate. Tap Edit to adjust.");
  });
});
