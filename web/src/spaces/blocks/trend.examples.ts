import type { TrendData } from "../types";

type Example = { name: string; heading: string; data: TrendData };

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const mmss = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

/** A result `days` after 1 September 2026, with its date as an ISO day and as text. */
function when(days: number): { date: string; dateText: string } {
  const d = new Date(Date.UTC(2026, 8, 1 + days));
  const iso = d.toISOString().slice(0, 10);
  return { date: iso, dateText: `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}` };
}

const point = (itemId: string, days: number, text: string, value: number) => ({
  itemId,
  ...when(days),
  value: { text, value },
});

/** Sixty 5 km times over sixty days: a slow slide with some bad days. Invented. */
const SIXTY = Array.from({ length: 60 }, (_, i) => {
  const seconds = Math.round(1860 - i * 3.4 + ((i * 37) % 41) - 20);
  return point(`s${i}`, i, mmss(seconds), seconds);
});

/** Invented data for the block lab (public repo): empty, one, typical, other directions, full, longest. */
export const examples: Example[] = [
  {
    name: "empty",
    heading: "Am I getting faster?",
    data: { itemId: "m-run", measure: "5 km time", unit: "min", points: [], target: { text: "24:00", value: 1440 }, direction: null, change: null, lowerIsBetter: true },
  },
  {
    name: "empty, no target",
    heading: "Weight",
    data: { itemId: "m-run", measure: "Morning weight", unit: "kg", points: [], target: null, direction: null, change: null, lowerIsBetter: null },
  },
  {
    name: "one",
    heading: "Am I getting faster?",
    data: {
      itemId: "m-run",
      measure: "5 km time",
      unit: "min",
      points: [point("a", 0, "28:40", 1720)],
      target: { text: "24:00", value: 1440 },
      direction: null,
      change: null,
      lowerIsBetter: true,
    },
  },
  {
    name: "typical",
    heading: "Am I getting faster?",
    data: {
      itemId: "m-run",
      measure: "5 km time",
      unit: "min",
      points: [
        point("a", 0, "31:05", 1865),
        point("b", 7, "30:12", 1812),
        point("c", 14, "29:20", 1760),
        point("d", 21, "28:31", 1711),
        point("e", 28, "28:02", 1682),
        point("f", 35, "27:12", 1632),
      ],
      target: { text: "24:00", value: 1440 },
      direction: "down",
      change: "down 3:53",
      lowerIsBetter: true,
    },
  },
  {
    name: "reached",
    heading: "Under 25",
    data: {
      itemId: "m-run",
      measure: "5 km time",
      unit: "min",
      points: [point("a", 0, "27:40", 1660), point("b", 20, "26:05", 1565), point("c", 41, "24:48", 1488)],
      target: { text: "25:00", value: 1500 },
      direction: "down",
      change: "down 2:52",
      lowerIsBetter: true,
    },
  },
  {
    name: "wrong way",
    heading: "Weight",
    data: {
      itemId: "m-run",
      measure: "Morning weight",
      unit: "kg",
      points: [point("a", 0, "71.2 kg", 71.2), point("b", 14, "71.9 kg", 71.9), point("c", 28, "72.8 kg", 72.8)],
      target: { text: "68 kg", value: 68 },
      direction: "up",
      change: "up 1.6 kg",
      lowerIsBetter: true,
    },
  },
  {
    name: "higher is better",
    heading: "Push-ups",
    data: {
      itemId: "m-run",
      measure: "Push-ups in one go",
      unit: "reps",
      points: [point("a", 0, "12", 12), point("b", 10, "15", 15), point("c", 20, "19", 19), point("d", 30, "22", 22)],
      target: { text: "30", value: 30 },
      direction: "up",
      change: "up 10 reps",
      lowerIsBetter: false,
    },
  },
  {
    name: "flat, no target",
    heading: "Resting heart rate",
    data: {
      itemId: "m-run",
      measure: "Resting heart rate",
      unit: "bpm",
      points: [point("a", 0, "58 bpm", 58), point("b", 14, "58 bpm", 58), point("c", 28, "58 bpm", 58)],
      target: null,
      direction: "flat",
      change: null,
      lowerIsBetter: null,
    },
  },
  {
    name: "same day",
    heading: "Two on one day",
    data: {
      itemId: "m-run",
      measure: "5 km time",
      unit: "min",
      points: [point("a", 0, "28:40", 1720), point("b", 0, "28:22", 1702)],
      target: { text: "24:00", value: 1440 },
      direction: "down",
      change: "down 0:18",
      lowerIsBetter: true,
    },
  },
  {
    name: "full",
    heading: "Sixty days of 5 km",
    data: {
      itemId: "m-run",
      measure: "5 km time",
      unit: "min",
      points: SIXTY,
      target: { text: "27:00", value: 1620 },
      direction: "down",
      change: `down ${mmss(SIXTY[0].value.value - SIXTY[59].value.value)}`,
      lowerIsBetter: true,
    },
  },
  {
    name: "longest",
    heading: "The slow, steady marathon build",
    data: {
      itemId: "m-run",
      measure: "Long run time over the full hilly coastal route",
      unit: "hours, minutes and seconds",
      points: [
        { itemId: "a", date: "2026-09-02", dateText: "Wednesday 2 September 2026", value: { text: "3 h 59 min 59 s", value: 14399 } },
        { itemId: "b", date: "2026-10-14", dateText: "Wednesday 14 October 2026", value: { text: "3 h 41 min 20 s", value: 13280 } },
        { itemId: "c", date: "2026-11-25", dateText: "Wednesday 25 November 2026", value: { text: "3 h 27 min 41 s", value: 12461 } },
      ],
      target: { text: "3 h 15 min 00 s", value: 11700 },
      direction: "down",
      change: "down 32 min 18 s",
      lowerIsBetter: true,
    },
  },
];
