import type { NotesData } from "../types";

type Note = NotesData["notes"][number];

/** Invented data for the block lab (public repo): empty, one, typical, full, longest, and a run of short ones. */
const typical: Note[] = [
  { itemId: "n1", text: "Ask Sam about the borrowed speaker.\nBring the long extension lead.", dateText: "Tue 5 Jan" },
  { itemId: "n2", text: "The hall closes at 10, so the cake goes out at 9.", dateText: "Sun 3 Jan" },
  { itemId: "n3", text: "Nina is vegetarian, Ravi cannot have shellfish.", dateText: "Fri 1 Jan" },
  { itemId: "n4", text: "Playlist: nothing slower than 100 beats a minute until the last half hour.", dateText: "Wed 30 Dec" },
];

const full: Note[] = Array.from({ length: 18 }, (_, i): Note => ({
  itemId: `fn${i + 1}`,
  text: i % 3 === 0 ? `Note ${i + 1}: a line to remember.` : `Note ${i + 1}: a longer thought, written down so it is not forgotten later in the week.`,
  dateText: `${(i % 28) + 1} Dec`,
}));

const unbroken = "Supercalifragilisticexpialidocious_and_then_some_more_letters_without_any_break_at_all_so_it_must_wrap";

export const examples: { name: string; heading: string; data: NotesData }[] = [
  { name: "empty", heading: "Notes", data: { notes: [], visible: 3 } },
  { name: "one", heading: "A note", data: { notes: [{ itemId: "o1", text: "Remember the candles.", dateText: "Mon 4 Jan" }], visible: 3 } },
  { name: "typical", heading: "What I wrote down", data: { notes: typical, visible: 3 } },
  { name: "full", heading: "Eighteen notes", data: { notes: full, visible: 4 } },
  {
    name: "longest",
    heading: "The longest heading that fits in forty",
    data: {
      notes: [
        {
          itemId: "g1",
          text: `${unbroken}\n\nA very long note that goes on across several paragraphs, because people do write like this when they are planning something big and have a lot on their mind. It keeps going so that the card must grow with it rather than cut it off, on a phone as well as on a wide screen.`,
          dateText: "Wednesday the thirtieth of December, in the evening, after dinner",
        },
        { itemId: "g2", text: unbroken, dateText: null },
        { itemId: "g3", text: "Short.", dateText: "Mon 4 Jan" },
        { itemId: "g4", text: "Another note that is hidden behind See all.", dateText: "Sun 3 Jan" },
      ],
      visible: 3,
    },
  },
  {
    name: "no dates",
    heading: "Loose thoughts",
    data: {
      notes: [
        { itemId: "d1", text: "Ask about parking.", dateText: null },
        { itemId: "d2", text: "Check the forecast the day before.", dateText: null },
      ],
      visible: 3,
    },
  },
];
