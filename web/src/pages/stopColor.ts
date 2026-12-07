/** A stop's colour, by its place in the order: the same on the stops row, the day pills, the Ideas map and
 * the route drawn for a trip with no photo. */
const STOP_COLORS = ["var(--pal-earth-slate)", "var(--pal-earth-ochre)", "var(--pal-earth-plum)", "var(--pal-slate)"];
export const stopColor = (index: number) => STOP_COLORS[((index % STOP_COLORS.length) + STOP_COLORS.length) % STOP_COLORS.length];
