import { useQuery } from "@tanstack/react-query";
import { useCallback } from "react";

import { api } from "./api";

export type Swatch = "sw-1" | "sw-2" | "sw-3" | "sw-4" | "rest";

/** Category name -> colour slot (1 to 4), as the server works it out: the four categories the person spent
 * most on over the last 90 days. Every other category is left out and is drawn in the stone. */
export type CategoryColours = Record<string, number>;

/** Under "summary" so it is refetched wherever spending changes (a save, an import, the outbox, a return to the
 * app); the server's ranking only moves when spending does. */
export const CATEGORY_COLOURS_KEY = ["summary", "category-colours"] as const;

/** The swatch class of a category by its name, the same on every screen: `sw-1` to `sw-4`, or `rest`. While the
 * colours load, or if they can't, every category is `rest`: never a guess from a screen's own row order. */
export function swatchFor(colours: CategoryColours | undefined, name: string | null | undefined): Swatch {
  const slot = name ? colours?.[name] : undefined;
  return slot === 1 || slot === 2 || slot === 3 || slot === 4 ? (`sw-${slot}` as const) : "rest";
}

export function useCategorySwatch(): (name: string | null | undefined) => Swatch {
  const colours = useQuery({
    queryKey: CATEGORY_COLOURS_KEY,
    queryFn: () => api<CategoryColours>("/categories/colours"),
    staleTime: 10 * 60_000,
  });
  const data = colours.data;
  return useCallback((name) => swatchFor(data, name), [data]);
}
