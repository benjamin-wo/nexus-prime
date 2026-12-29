import type { FlagsData } from "../types";

type Flag = FlagsData["flags"][number];

const flag = (
  n: number,
  label: string,
  day: number,
  state: Flag["state"],
  whenText: string,
  at: number,
): Flag => ({
  itemId: `flag-${n}`,
  label,
  date: `2027-03-${String(day).padStart(2, "0")}`,
  dateText: `${day} Mar`,
  whenText,
  state,
  at,
});

/** Invented data for the block lab (public repo): empty, one, typical, full, longest. */
export const examples: { name: string; heading: string; data: FlagsData }[] = [
  { name: "empty", heading: "Jobs to do", data: { flags: [], todayAt: null, undated: [] } },
  {
    name: "one",
    heading: "Next job",
    data: { flags: [flag(1, "Book the venue", 12, "ahead", "in 3 days", 1)], todayAt: 0, undated: [] },
  },
  {
    name: "typical",
    heading: "Jobs to do",
    data: {
      flags: [
        flag(1, "Send invitations", 6, "done", "3 days ago", 0),
        flag(2, "Order the cake", 8, "overdue", "1 day ago", 0.2),
        flag(3, "Confirm the caterer", 9, "today", "Today", 0.3),
        flag(4, "Buy balloons", 12, "ahead", "in 3 days", 0.55),
        flag(5, "Make a playlist", 14, "ahead", "in 5 days", 0.75),
      ],
      todayAt: 0.3,
      undated: [],
    },
  },
  {
    name: "full",
    heading: "Twelve jobs",
    data: {
      flags: [
        flag(1, "Pick a date", 1, "done", "8 days ago", 0),
        flag(2, "Send invitations", 3, "done", "6 days ago", 0.1),
        flag(3, "Book the hall", 4, "done", "5 days ago", 0.15),
        flag(4, "Order the cake", 7, "overdue", "2 days ago", 0.3),
        flag(5, "Hire speakers", 8, "overdue", "1 day ago", 0.4),
        flag(6, "Confirm the caterer", 9, "today", "Today", 0.5),
        flag(7, "Buy balloons", 11, "ahead", "in 2 days", 0.6),
        flag(8, "Make a playlist", 12, "ahead", "in 3 days", 0.65),
        flag(9, "Print the menu", 14, "ahead", "in 5 days", 0.7),
        flag(10, "Set out chairs", 15, "ahead", "in 6 days", 0.8),
        flag(11, "Collect the cake", 16, "ahead", "in 7 days", 0.9),
        flag(12, "Wash up", 17, "ahead", "in 8 days", 1),
      ],
      todayAt: 0.5,
      undated: [],
    },
  },
  {
    name: "longest",
    heading: "Every job has a long name",
    data: {
      flags: [
        flag(1, "Photographer confirmation", 8, "overdue", "1 day ago", 0),
        flag(2, "Confirm venue with caterer", 9, "today", "Today", 0.3),
        flag(3, "Collect decorations from Auntie Margaret", 10, "ahead", "in 1 day", 0.5),
        flag(4, "Pick up the extra-large birthday cake", 11, "ahead", "in 2 days", 0.7),
        flag(5, "Return chairs borrowed from neighbours", 12, "done", "3 days ago", 0.9),
      ],
      todayAt: 0.3,
      undated: [],
    },
  },
  {
    name: "with undated",
    heading: "Jobs to do",
    data: {
      flags: [
        flag(1, "Book the venue", 12, "done", "3 days ago", 0),
        flag(2, "Send invitations", 15, "ahead", "in 1 day", 1),
      ],
      todayAt: 0.5,
      undated: [
        { itemId: "u1", label: "Buy candles", done: false },
        { itemId: "u2", label: "Ask Auntie Margaret about the borrowed chairs and the long extension lead", done: false },
        { itemId: "u3", label: "Pick a playlist", done: true },
      ],
    },
  },
];
