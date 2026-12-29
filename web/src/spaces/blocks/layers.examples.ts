import type { LayersData } from "../types";

/** Invented data for the block lab (public repo): empty, one, typical, full and longest, and the awkward ones. */

type Layer = LayersData["layers"][number];

function layer(id: string, label: string, text: string, value: number, total: number, spent: boolean): Layer {
  return { itemIds: [id], label, amount: { text, value }, share: value / total, spent };
}

export const examples: { name: string; heading: string; data: LayersData }[] = [
  {
    name: "empty",
    heading: "Where is the money going?",
    data: { layers: [], total: { text: "Nothing yet", value: 0 }, budget: null, left: null, over: false, unavailable: [] },
  },
  {
    name: "empty with budget",
    heading: "Kitchen budget",
    data: {
      layers: [],
      total: { text: "Nothing yet", value: 0 },
      budget: { text: "$12,000", value: 12000 },
      left: { text: "$12,000", value: 12000 },
      over: false,
      unavailable: [],
    },
  },
  {
    name: "one",
    heading: "Where is it going?",
    data: {
      layers: [layer("c1", "Paint", "$180", 180, 180, true)],
      total: { text: "$180", value: 180 },
      budget: { text: "$600", value: 600 },
      left: { text: "$420", value: 420 },
      over: false,
      unavailable: [],
    },
  },
  {
    name: "typical",
    heading: "Kitchen budget",
    data: {
      layers: [
        layer("c1", "Cabinets", "$4,800", 4800, 8600, true),
        layer("c2", "Worktop", "$2,100", 2100, 8600, false),
        layer("c3", "Tiles", "$900", 900, 8600, true),
        layer("c4", "Paint", "$480", 480, 8600, false),
        layer("c5", "Handles", "$320", 320, 8600, false),
      ],
      total: { text: "$8,600", value: 8600 },
      budget: { text: "$12,000", value: 12000 },
      left: { text: "$3,400", value: 3400 },
      over: false,
      unavailable: [],
    },
  },
  {
    name: "full",
    heading: "Everything so far",
    data: {
      layers: [
        layer("c1", "Cabinets", "$4,800", 4800, 11760, true),
        layer("c2", "Worktop", "$2,100", 2100, 11760, false),
        layer("c3", "Appliances", "$1,650", 1650, 11760, true),
        layer("c4", "Tiles", "$900", 900, 11760, true),
        layer("c5", "Plumber", "$700", 700, 11760, false),
        layer("c6", "Paint", "$480", 480, 11760, false),
        layer("c7", "Handles", "$320", 320, 11760, false),
        layer("c8", "Lighting", "$280", 280, 11760, true),
        layer("c9", "Skip hire", "$210", 210, 11760, true),
        {
          itemIds: ["c10", "c11"],
          label: "Other: bin bags, tape",
          amount: { text: "$320", value: 320 },
          share: 320 / 11760,
          spent: false,
        },
      ],
      total: { text: "$11,760", value: 11760 },
      budget: { text: "$12,000", value: 12000 },
      left: { text: "$240", value: 240 },
      over: false,
      unavailable: [],
    },
  },
  {
    name: "longest",
    heading: "Where is the money going on the whole renovation?",
    data: {
      layers: [
        layer("c1", "Structural engineer's survey and the full set of drawings for the extension", "$128,400.00", 128400, 190000, false),
        layer("c2", "Scaffolding hire for the rear elevation, including the extra month", "$21,950.50", 21950.5, 190000, true),
        layer("c3", "Extraordinarily long supplier name Konstantinopoulou-Featherstonehaugh & Sons", "$18,000.00", 18000, 190000, true),
        {
          itemIds: ["c4", "c5", "c6"],
          label: "Other: skip hire, parking permit, tea for the builders",
          amount: { text: "$21,649.50", value: 21649.5 },
          share: 21649.5 / 190000,
          spent: false,
        },
      ],
      total: { text: "$190,000.00", value: 190000 },
      budget: { text: "$180,000.00", value: 180000 },
      left: { text: "$10,000.00", value: 10000 },
      over: true,
      unavailable: [],
    },
  },
  {
    name: "over budget",
    heading: "Party budget",
    data: {
      layers: [
        layer("c1", "Venue", "$900", 900, 1720, true),
        layer("c2", "Food", "$520", 520, 1720, true),
        layer("c3", "Drinks", "$300", 300, 1720, false),
      ],
      total: { text: "$1,720", value: 1720 },
      budget: { text: "$1,500", value: 1500 },
      left: { text: "$220", value: 220 },
      over: true,
      unavailable: [],
    },
  },
  {
    name: "no budget",
    heading: "Costs so far",
    data: {
      layers: [
        layer("c1", "Flights", "$640", 640, 1000, true),
        layer("c2", "Hotel", "$360", 360, 1000, false),
      ],
      total: { text: "$1,000", value: 1000 },
      budget: null,
      left: null,
      over: false,
      unavailable: [],
    },
  },
  {
    name: "one huge, many tiny",
    heading: "Where is the money going?",
    data: {
      layers: [
        layer("c1", "Deposit on the house", "$48,000", 48000, 48160, true),
        layer("c2", "Keys", "$30", 30, 48160, true),
        layer("c3", "Stamps", "$25", 25, 48160, true),
        layer("c4", "Bulbs", "$20", 20, 48160, false),
        layer("c5", "Tape", "$15", 15, 48160, false),
        layer("c6", "Glue", "$12", 12, 48160, false),
        layer("c7", "Hooks", "$10", 10, 48160, false),
        layer("c8", "Screws", "$8", 8, 48160, false),
        layer("c9", "Bags", "$6", 6, 48160, false),
        {
          itemIds: ["c10", "c11", "c12"],
          label: "Other: batteries, string, labels",
          amount: { text: "$34", value: 34 },
          share: 34 / 48160,
          spent: false,
        },
      ],
      total: { text: "$48,160", value: 48160 },
      budget: { text: "$50,000", value: 50000 },
      left: { text: "$1,840", value: 1840 },
      over: false,
      unavailable: [],
    },
  },
  {
    name: "some not counted",
    heading: "Where is the money going?",
    data: {
      layers: [
        layer("c1", "Paint", "$180", 180, 260, true),
        layer("c2", "Brushes", "$80", 80, 260, false),
      ],
      total: { text: "$260", value: 260 },
      budget: { text: "$600", value: 600 },
      left: { text: "$340", value: 340 },
      over: false,
      unavailable: [
        { itemId: "c3", label: "Venue deposit", reason: "removed from your ledger" },
        { itemId: "c4", label: "Hire of the hall for the whole weekend including cleaning", reason: "in EUR, not USD" },
      ],
    },
  },
  {
    name: "none counted",
    heading: "Where is the money going?",
    data: {
      layers: [],
      total: { text: "Nothing yet", value: 0 },
      budget: null,
      left: null,
      over: false,
      unavailable: [{ itemId: "c1", label: "Deposit", reason: "removed from your ledger" }],
    },
  },
];
