import type { PersonStatus, TableData } from "../types";

/** Invented data for the block lab (public repo): empty, one, typical, full and longest, and a few awkward ones. */

const STATUS_TEXT: Record<PersonStatus, string> = { in: "Coming", maybe: "Maybe", waiting: "No reply yet", out: "Can't come" };
const TALLY_TEXT: Record<PersonStatus, (n: number) => string> = {
  in: (n) => `${n} in`,
  maybe: (n) => `${n} maybe`,
  waiting: (n) => `${n} still to reply`,
  out: (n) => `${n} can't come`,
};

type Person = [name: string, status: PersonStatus, note?: string];

/** What the server would send: the rows, the tally in display order, and the headline. */
function table(people: Person[], headlineText?: string): TableData {
  const rows = people.map(([name, status, note], i) => ({
    itemId: `p${i + 1}`,
    name,
    status,
    statusText: STATUS_TEXT[status],
    note: note ?? null,
  }));
  const tally = (["in", "maybe", "waiting", "out"] as const)
    .map((status) => ({ status, count: rows.filter((r) => r.status === status).length }))
    .filter((t) => t.count > 0)
    .map((t) => ({ ...t, text: TALLY_TEXT[t.status](t.count) }));
  const coming = rows.filter((r) => r.status === "in").length;
  return { rows, tally, headline: { text: headlineText ?? `${coming} in`, value: coming } };
}

const NAMES = [
  "Ada", "Ben", "Chloe", "Dev", "Esi", "Femi", "Gus", "Hana", "Ivo", "June", "Kai", "Lena",
  "Milo", "Noor", "Otto", "Pia", "Quinn", "Ravi", "Sol", "Tess", "Uma", "Vik", "Wren", "Yara",
];
const CYCLE: PersonStatus[] = ["in", "waiting", "in", "maybe", "in", "out", "waiting", "in"];

export const examples: { name: string; heading: string; data: TableData }[] = [
  {
    name: "empty",
    heading: "Who's coming?",
    data: table([], "0 in"),
  },
  {
    name: "one",
    heading: "Who's coming?",
    data: table([["Ada", "waiting"]]),
  },
  {
    name: "typical",
    heading: "Team dinner",
    data: table([
      ["Ada", "in"],
      ["Ben", "in", "Vegetarian"],
      ["Chloe", "in"],
      ["Dev", "maybe", "Will confirm Friday"],
      ["Esi", "in"],
      ["Femi", "waiting"],
      ["Gus", "out", "Away that week"],
      ["Hana", "waiting"],
      ["Ivo", "in"],
    ]),
  },
  {
    name: "full",
    heading: "Everyone",
    data: table(NAMES.map((name, i): Person => [name, CYCLE[i % CYCLE.length]])),
  },
  {
    name: "longest",
    heading: "Who is in for the long weekend away?",
    data: table(
      [
        ["Alexandra Konstantinopoulou-Featherstonehaugh", "in", "Bringing the folding table, six chairs and the large speaker for the garden"],
        ["Alexei", "in"],
        ["Álvaro", "maybe", "Depends on the flights"],
        ["Anna", "waiting"],
        ["Ahmed", "waiting"],
        ["李雷", "in", "No peanuts"],
        ["محمد", "in"],
        ["Ольга", "maybe"],
        ["🧑‍🍳 Sam", "in"],
        ["🎉 Pat", "waiting"],
        ["Dr. Wolfeschlegelsteinhausenbergerdorff", "out", "Sends love"],
        ["(plus one)", "maybe"],
      ],
      "7 of 12 in, 2 not sure",
    ),
  },
  {
    name: "all waiting",
    heading: "Invites out",
    data: table(NAMES.slice(0, 6).map((name): Person => [name, "waiting"])),
  },
  {
    name: "all in",
    heading: "Full house",
    data: table(NAMES.slice(0, 8).map((name): Person => [name, "in"])),
  },
];
