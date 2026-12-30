/**
 * Whether a block's own line naming its measure would only repeat the heading the frame already draws above it
 * ("Push-ups" over "Push-ups", or "10 km" over "10 km time"). It compares words, not letters: case, punctuation and
 * order do not matter. `shown` is what the block already says elsewhere (a race writes its distance in its key, and
 * its figures are all times), so those words are left out of both names before they are compared. A name that
 * says something the other does not ("Spring 10K" over "10 km time") is never a repeat, and neither is any name
 * under no heading. The measure's name stays on the block's buttons (`Log <measure>`) either way.
 */
export function repeatsHeading(heading: string, measure: string, shown: readonly string[] = []): boolean {
  const words = (text: string) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
  const known = new Set(shown.flatMap(words));
  const bare = (text: string) => new Set(words(text).filter((w) => !known.has(w)));
  const [h, m] = [bare(heading), bare(measure)];
  return heading.trim() !== "" && h.size === m.size && [...h].every((w) => m.has(w));
}
