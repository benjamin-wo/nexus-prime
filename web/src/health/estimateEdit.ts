import type { ItemInput, MealItem } from "./bodyApi";

/** What the Edit sheet shows for an estimated item: the weight and the four figures, as typed. */
export type Figures = { grams: string; kcal: string; protein_g: string; carbs_g: string; fat_g: string };
/** What the item is made of per 100 g: a new weight rescales the figures from this, never from the shown (rounded) ones. */
export type Per100 = { kcal: number; protein_g: number; carbs_g: number; fat_g: number };
export type Edit = { figures: Figures; per100: Per100 };

const KEYS = ["kcal", "protein_g", "carbs_g", "fat_g"] as const;
type Key = (typeof KEYS)[number];

const round = (key: Key, v: number) => (key === "kcal" ? String(Math.round(v)) : String(Math.round(v * 10) / 10));
const positive = (s: string) => Number.isFinite(Number(s)) && Number(s) > 0;

/** The editable state of an item with figures, or null when it has none to edit (a database food, or numbers-free mode). */
export function startEdit(i: MealItem): Edit | null {
  if ((i.source_detail !== "ai_estimate" && i.source_detail !== "user") || !i.nutrients || !positive(i.grams)) return null;
  const grams = Number(i.grams);
  const n = i.nutrients;
  const per100 = Object.fromEntries(KEYS.map((k) => [k, (Number(n[k]) / grams) * 100])) as Per100;
  return { figures: { grams: i.grams, kcal: round("kcal", Number(n.kcal)), protein_g: round("protein_g", Number(n.protein_g)), carbs_g: round("carbs_g", Number(n.carbs_g)), fat_g: round("fat_g", Number(n.fat_g)) }, per100 };
}

/** A new weight: the figures follow from per 100 g. While the weight isn't a number the figures stay as they are. */
export function setGrams(e: Edit, grams: string): Edit {
  if (!positive(grams)) return { ...e, figures: { ...e.figures, grams } };
  const g = Number(grams);
  const scaled = Object.fromEntries(KEYS.map((k) => [k, round(k, (e.per100[k] * g) / 100)])) as Record<Key, string>;
  return { ...e, figures: { grams, ...scaled } };
}

/** A figure typed over: what the item is made of per 100 g changes with it. */
export function setFigure(e: Edit, key: Key, value: string): Edit {
  const g = Number(e.figures.grams);
  const per100 = positive(value) || value === "0" ? { ...e.per100, [key]: (Number(value) / g) * 100 } : e.per100;
  return { figures: { ...e.figures, [key]: value }, per100 };
}

/** Whether every field holds a number the server will take. */
export const valid = (e: Edit) => positive(e.figures.grams) && positive(e.figures.kcal) && KEYS.slice(1).every((k) => Number.isFinite(Number(e.figures[k])) && e.figures[k].trim() !== "" && Number(e.figures[k]) >= 0);

/** The item as the PATCH takes it: its own figures, so the server can keep them as the person's dish. */
export function editedInput(i: MealItem, e: Edit): ItemInput {
  const changedGrams = Number(e.figures.grams) !== Number(i.grams);
  return {
    id: i.id,
    food_id: null,
    name: i.name,
    grams: e.figures.grams,
    label: changedGrams ? `${Number(e.figures.grams)} g` : i.label,
    cooking: i.cooking,
    note: i.note,
    source_detail: i.source_detail === "user" ? "user" : "ai_estimate",
    estimate: { kcal: e.figures.kcal, protein_g: e.figures.protein_g, carbs_g: e.figures.carbs_g, fat_g: e.figures.fat_g },
  };
}
