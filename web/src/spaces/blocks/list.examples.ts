import type { ListData } from "../types";

type Row = ListData["rows"][number];

/** Invented data for the block lab (public repo): empty, one, typical, full, longest, and a plain-text list. */
const typicalRows: Row[] = [
  { itemId: "l1", kind: "task", title: "Book the hall for Saturday", detail: "Due Fri 8 Jan", figure: null, done: true },
  { itemId: "l2", kind: "task", title: "Order the cake", detail: "Due Mon 11 Jan", figure: null, done: false },
  { itemId: "l3", kind: "person", title: "Maya Okafor", detail: "Coming, plus one", figure: null, done: null },
  { itemId: "l4", kind: "cost", title: "Venue deposit", detail: "Paid", figure: { text: "SGD 250.00", value: 250 }, done: null },
  { itemId: "l5", kind: "measure", title: "Laps swum", detail: "Goal 40 a week", figure: { text: "26 of 40", value: 26 }, done: null },
  { itemId: "l6", kind: "result", title: "5 km time", detail: "Sat 2 Jan", figure: { text: "27:14", value: 1634 }, done: null },
  { itemId: "l7", kind: "note", title: "Ask about a quiet corner for the grandparents", detail: null, figure: null, done: null },
  { itemId: "l8", kind: "person", title: "Tomas Lindqvist", detail: "Waiting for a reply", figure: null, done: null },
];

const names = ["Ada", "Bram", "Chen", "Dalia", "Emre", "Farah", "Goran", "Hana", "Ivo", "Jun"];
const fullRows: Row[] = Array.from({ length: 24 }, (_, i): Row => {
  const kind = (["task", "person", "cost", "result", "measure", "note"] as const)[i % 6];
  return {
    itemId: `f${i + 1}`,
    kind,
    title: kind === "person" ? `${names[i % names.length]} Vega` : `${kind[0].toUpperCase()}${kind.slice(1)} number ${i + 1}`,
    detail: i % 2 === 0 ? `Item ${i + 1} of 24` : null,
    figure: kind === "cost" ? { text: `SGD ${(i + 1) * 12}.50`, value: (i + 1) * 12.5 } : null,
    done: kind === "task" ? i % 4 === 0 : null,
  };
});

const unbroken = "Pneumonoultramicroscopicsilicovolcanoconiosisandotherlongwordsthatnevergetbroken";

export const examples: { name: string; heading: string; data: ListData }[] = [
  { name: "empty", heading: "Everything so far", data: { rows: [], visible: 5 } },
  {
    name: "one",
    heading: "One thing to do",
    data: {
      rows: [{ itemId: "o1", kind: "task", title: "Pick up the balloons", detail: "Due Sat 16 Jan", figure: null, done: false }],
      visible: 5,
    },
  },
  { name: "typical", heading: "Everything so far", data: { rows: typicalRows, visible: 5 } },
  { name: "full", heading: "All twenty-four items", data: { rows: fullRows, visible: 6 } },
  {
    name: "longest",
    heading: "The longest heading that fits in forty",
    data: {
      rows: [
        {
          itemId: "g1",
          kind: "task",
          title: `Confirm with the caterer that every dish on the long menu, including the ${unbroken}, is nut free`,
          detail: `Due Thursday the twenty-first of January, before the final head count goes out to everyone invited`,
          figure: { text: "SGD 1,234,567.89 for the whole menu, drinks and service", value: 1234567.89 },
          done: false,
        },
        {
          itemId: "g2",
          kind: "person",
          title: unbroken,
          detail: unbroken,
          figure: { text: unbroken, value: 1 },
          done: null,
        },
        {
          itemId: "g3",
          kind: "cost",
          title: "Hire of the long-named sound system and the lights for the evening",
          detail: "Paid in full on the booking date",
          figure: { text: "SGD 18,000.00", value: 18000 },
          done: null,
        },
        { itemId: "g4", kind: "result", title: "Time for the longest race of the whole season", detail: null, figure: { text: "3:59:59", value: 14399 }, done: null },
      ],
      visible: 3,
    },
  },
  {
    name: "short list, all shown",
    heading: "Three things",
    data: {
      rows: typicalRows.slice(0, 3),
      visible: 5,
    },
  },
];
