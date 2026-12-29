import type { FillData } from "../types";

/** Invented data for the block lab (public repo): empty, one, typical, full, longest, and the ends of the range. */
export const examples: { name: string; heading: string; data: FillData }[] = [
  {
    name: "empty",
    heading: "Laps this month",
    data: {
      itemId: "measure-1",
      measure: "Laps swum",
      done: { text: "0", value: 0 },
      total: { text: "20", value: 20 },
      remaining: { text: "20", value: 20 },
      shape: "marks",
      fraction: 0,
    },
  },
  {
    name: "one",
    heading: "One to go",
    data: {
      itemId: "measure-2",
      measure: "Chin-up",
      done: { text: "0", value: 0 },
      total: { text: "1", value: 1 },
      remaining: { text: "1", value: 1 },
      shape: "marks",
      fraction: 0,
    },
  },
  {
    name: "typical",
    heading: "Push-ups",
    data: {
      itemId: "measure-3",
      measure: "Push-ups",
      done: { text: "14", value: 14 },
      total: { text: "30", value: 30 },
      remaining: { text: "16", value: 16 },
      shape: "marks",
      fraction: 14 / 30,
    },
  },
  {
    name: "full",
    heading: "Sixty sit-ups",
    data: {
      itemId: "measure-4",
      measure: "Sit-ups",
      done: { text: "47", value: 47 },
      total: { text: "60", value: 60 },
      remaining: { text: "13", value: 13 },
      shape: "marks",
      fraction: 47 / 60,
    },
  },
  {
    name: "longest",
    heading: "Pages of the long book",
    data: {
      itemId: "measure-5",
      measure: "Strict chest-to-floor push-ups, two-second pause at the bottom",
      done: { text: "1,204", value: 1204 },
      total: { text: "5,000", value: 5000 },
      remaining: { text: "3,796", value: 3796 },
      shape: "bar",
      fraction: 1204 / 5000,
    },
  },
  {
    name: "reached",
    heading: "Target met",
    data: {
      itemId: "measure-6",
      measure: "Jars filled",
      done: { text: "12", value: 12 },
      total: { text: "12", value: 12 },
      remaining: { text: "0", value: 0 },
      shape: "marks",
      fraction: 1,
    },
  },
  {
    name: "past the target",
    heading: "Past the target",
    data: {
      itemId: "measure-7",
      measure: "Pull-ups",
      done: { text: "26", value: 26 },
      total: { text: "20", value: 20 },
      remaining: { text: "0", value: 0 },
      shape: "marks",
      fraction: 1,
    },
  },
  {
    name: "bar reached",
    heading: "Target met, bar",
    data: {
      itemId: "measure-8",
      measure: "Steps walked (thousands)",
      done: { text: "180", value: 180 },
      total: { text: "150", value: 150 },
      remaining: { text: "0", value: 0 },
      shape: "bar",
      fraction: 1,
    },
  },
];
