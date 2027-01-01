import { describe, expect, it } from "vitest";

import type { Budget, BudgetMonth, CashFlow, FeedItem, Today, TripDetail } from "./api";
import { dateLabel, dayRibbon, forToday, headline, heldMoves, notableMove, primeLine, type Part } from "./brief";

const sgd = (amount: string) => ({ amount, currency: "SGD" });
const text = (parts: Part[]) => parts.map((p) => p.text).join("");
const budget = (limit: string): Budget => ({
  id: "b", category_id: null, name: "Overall", limit: sgd(limit), usual_limit: sgd(limit), overridden: false, override_months: [], spent: sgd("0"), remaining: sgd("0"), percent: 0, unconverted: [],
});
const need = (over: Partial<FeedItem> = {}): FeedItem => ({
  department: "accounting", kind: "bill", text: "Rent due tomorrow", link: "/accounting/budgets", urgent: false, when: "soon", actions: [], ...over,
});

describe("dateLabel", () => {
  it("is the weekday, day and month on the user's calendar", () => {
    expect(dateLabel("Asia/Singapore", new Date("2026-11-22T04:00:00Z"))).toBe("Sunday, 22 November");
    // 17:00 UTC is already the next day in Singapore.
    expect(dateLabel("Asia/Singapore", new Date("2026-11-22T17:00:00Z"))).toBe("Monday, 23 November");
  });
});

describe("headline", () => {
  const noon = new Date("2026-11-22T04:00:00Z"); // 22 November in Singapore: 8 days to go
  const at = (over: Omit<Parameters<typeof headline>[0], "timezone" | "now">) => headline({ timezone: "Asia/Singapore", now: noon, ...over });

  it("is null until the month's spending is known", () => {
    expect(at({})).toBeNull();
  });

  it("with a budget says what is left, a day's worth for the days to come, and the comparison in words", () => {
    const h = at({ spent: sgd("1000"), overall: budget("3000"), lastMonthToDate: sgd("1500") })!;
    expect(h).toMatchObject({ over: false, kind: "left", figure: sgd("2000") });
    expect(text(h.sentence)).toBe("left for November. About 250 a day for the next 8 days, and 500.00 less spent than by this time in October.");
    expect(h.sentence.filter((p) => p.hl).map((p) => p.text)).toEqual(["250", "500.00"]);
    // More is said in words too.
    expect(text(at({ spent: sgd("1000"), overall: budget("3000"), lastMonthToDate: sgd("900") })!.sentence)).toContain("100.00 more spent than by this time in October");
  });

  it("rounds a day's worth to whole units", () => {
    // 2000 left over 8 days is 250; 2001 is 250.125, still 250; 2003 is 250.375, still 250; 2005 is 250.6, 251.
    expect(text(at({ spent: sgd("995"), overall: budget("3000") })!.sentence)).toBe("left for November. About 251 a day for the next 8 days.");
  });

  it("leaves the comparison out when last month's figure is not known, or is the same", () => {
    expect(text(at({ spent: sgd("1000"), overall: budget("3000") })!.sentence)).not.toContain("October");
    expect(text(at({ spent: sgd("1000"), overall: budget("3000"), lastMonthToDate: sgd("1000") })!.sentence)).not.toContain("October");
  });

  it("drops the a-day clause on the last day, in the singular on the one before", () => {
    const last = headline({ spent: sgd("1000"), overall: budget("3000"), lastMonthToDate: sgd("1500"), timezone: "Asia/Singapore", now: new Date("2026-11-30T04:00:00Z") })!;
    expect(text(last.sentence)).toBe("left for November, with 500.00 less spent than by this time in October.");
    const before = headline({ spent: sgd("1000"), overall: budget("3000"), timezone: "Asia/Singapore", now: new Date("2026-11-29T04:00:00Z") })!;
    expect(text(before.sentence)).toBe("left for November. About 2,000 a day for the next day.");
  });

  it("when over the budget shows the spending in rose and says by how much", () => {
    const h = at({ spent: sgd("3214"), overall: budget("3000"), lastMonthToDate: sgd("3000") })!;
    expect(h).toMatchObject({ over: true, kind: "spent", figure: sgd("3214") });
    expect(text(h.sentence)).toBe("spent, over for November by 214.00, and 214.00 more spent than by this time in October.");
    expect(text(h.sentence)).not.toContain("a day");
  });

  it("with no budget says what was spent, and the comparison", () => {
    const h = at({ spent: sgd("412"), lastMonthToDate: sgd("500") })!;
    expect(h).toMatchObject({ over: false, kind: "spent", figure: sgd("412") });
    expect(text(h.sentence)).toBe("spent in November, 88.00 less than by this time in October.");
    expect(text(at({ spent: sgd("412") })!.sentence)).toBe("spent in November.");
  });

  it("names the month before January's as December", () => {
    const h = headline({ spent: sgd("10"), lastMonthToDate: sgd("5"), timezone: "Asia/Singapore", now: new Date("2027-01-10T04:00:00Z") })!;
    expect(text(h.sentence)).toBe("spent in January, 5.00 more than by this time in December.");
  });
});

describe("notableMove", () => {
  const mover = (symbol: string, day_percent: string, held = true) => ({
    symbol, held, price: "131.50", day_percent, price_kind: "live" as const, price_at: null, price_day: "2026-09-28", headline: null,
  });
  const today = (movers: ReturnType<typeof mover>[], session: "live" | "closed_today" | "previous" = "live") => ({
    session, day: "2026-09-28", change: sgd("16.25"), percent: "0.96", price_kind: "live" as const, as_of_at: null, holds: true, movers, prices: true,
  });

  it("takes the held stock that moved most, when it moved by 3% or more", () => {
    expect(notableMove(today([mover("AMD", "1.2"), mover("NVDA", "-5.1")]))).toMatchObject({ symbol: "NVDA", percent: -5.1, session: "live" });
    expect(notableMove(today([mover("AMD", "2.9"), mover("NVDA", "-2.1")]))).toBeNull();
    expect(notableMove(today([mover("AMD", "3")]))).toMatchObject({ symbol: "AMD" });
    // A watched stock is not the user's, and no session is nothing to say.
    expect(notableMove(today([mover("AMD", "9", false)]))).toBeNull();
    expect(notableMove(undefined)).toBeNull();
    expect(notableMove(null)).toBeNull();
  });
});

describe("forToday", () => {
  const move = (percent: number, session: "live" | "closed_today" | "previous" = "live") => ({ symbol: "NVDA", percent, session });
  const trip = (status: "ongoing" | "upcoming", gaps = 0, days_until = 12) =>
    ({
      trip: { id: "t1", destination: "Tokyo", status, days_until, day_number: 3, days: 6 },
      ready: { nights_without_stay: Array.from({ length: gaps }, (_, i) => `2026-12-0${i + 1}`) },
    }) as unknown as TripDetail;

  it("shows the actionable watch in place of a generic countdown for the same trip", () => {
    const alert = need({ department: "travel", kind: "family_watch", when: "today",
      text: "Garden tour overlaps family time", link: "/travel/trips/t1?tab=prep&watch=day" });
    const rows = forToday({ trip: trip("upcoming", 0, 1), needs: [alert] });
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ lead: "Radar", title: alert.text, link: alert.link });
    expect(forToday({ trip: trip("upcoming", 1, 1), needs: [alert] })).toHaveLength(2);
  });

  it("has nothing for nothing", () => {
    expect(forToday({})).toEqual([]);
  });

  it("writes a market row from the move, by session", () => {
    expect(forToday({ move: move(-5.1) })[0]).toMatchObject({ title: "NVDA is down 5.1% today", word: "See stock", link: "/investment/stocks/NVDA" });
    expect(forToday({ move: move(4.4, "closed_today") })[0].title).toBe("NVDA rose 4.4% today");
    // No day in the data: still not "today".
    expect(forToday({ move: move(-5.1, "previous") })[0].title).toBe("NVDA fell 5.1% in the last session");
  });

  it("names the close when the price is from a past day: Friday's on a Saturday", () => {
    const saturday = new Date("2026-12-19T09:00:00Z");
    const friday = { symbol: "CRWV", percent: 7.56, session: "previous" as const, day: "2026-12-18" };
    expect(forToday({ move: friday, now: saturday })[0]).toMatchObject({ title: "CRWV rose 7.56% on Friday", lead: "Last close", word: "See stock" });
    expect(forToday({ move: { ...friday, percent: -4 }, now: saturday })[0].title).toBe("CRWV fell 4% on Friday");
    // A close more than a week old reads as a date.
    expect(forToday({ move: { ...friday, day: "2026-12-04" }, now: saturday })[0].title).toBe("CRWV rose 7.56% on 4 Dec");
    // After today's close it is still today.
    expect(forToday({ move: { ...friday, session: "closed_today" }, now: saturday })[0].title).toBe("CRWV rose 7.56% today");
    expect(primeLine(forToday({ move: friday, now: saturday }))).toBe("CRWV rose 7.56% on Friday.");
  });

  it("carries the close's day and the Invest page's figure from the session's movers", () => {
    const today = {
      session: "previous", day: "2026-12-18",
      movers: [
        { symbol: "CRWV", held: true, day_percent: "7.56", price_day: "2026-12-18" },
        { symbol: "TSLA", held: false, day_percent: "9.1", price_day: "2026-12-18" },
        { symbol: "AMD", held: true, day_percent: "1.2", price_day: "2026-12-18" },
      ],
    } as unknown as Today;
    expect(heldMoves(today)).toEqual([
      { symbol: "CRWV", percent: 7.56, session: "previous", day: "2026-12-18" },
      { symbol: "AMD", percent: 1.2, session: "previous", day: "2026-12-18" },
    ]);
    expect(notableMove(today)).toMatchObject({ symbol: "CRWV", percent: 7.56, day: "2026-12-18" });
  });

  it("shows a stock once: the server's big-move item for it gives way to the session's own figure", () => {
    const saturday = new Date("2026-12-19T09:00:00Z");
    const crwv = { symbol: "CRWV", percent: 7.56, session: "previous" as const, day: "2026-12-18" };
    const alert = need({ department: "investment", kind: "big_move", text: "CRWV +5.4% today", link: "/investment/stocks/CRWV", when: "today" });
    const rows = forToday({ needs: [alert], move: crwv, moves: [crwv], now: saturday });
    expect(rows.map((r) => r.title)).toEqual(["CRWV rose 7.56% on Friday"]);
    // A held stock below the notable line still replaces its alert, in the session's figure.
    const amd = { symbol: "AMD", percent: 1.2, session: "previous" as const, day: "2026-12-18" };
    const amdAlert = need({ department: "investment", kind: "big_move", text: "AMD +5.4% today", link: "/investment/stocks/AMD", when: "today" });
    expect(forToday({ needs: [amdAlert], moves: [amd], now: saturday }).map((r) => r.title)).toEqual(["AMD rose 1.2% on Friday"]);
    // A stock the session does not have keeps the server's item; other items on the same stock stay.
    expect(forToday({ needs: [alert] }).map((r) => r.title)).toEqual(["CRWV +5.4% today"]);
    const stop = need({ department: "investment", kind: "plan_hit", text: "CRWV reached its stop", link: "/investment/plans/p1", when: "now", urgent: true });
    expect(forToday({ needs: [stop, alert], move: crwv, moves: [crwv], now: saturday }).map((r) => r.title)).toEqual(["CRWV reached its stop", "CRWV rose 7.56% on Friday"]);
  });

  it("ends each row in a short verb for where it goes, and leads waiting things with Waiting or To do", () => {
    const word = (over: Partial<FeedItem>) => forToday({ needs: [need(over)] })[0];
    expect(word({ kind: "budget", subject: "Dining Out", percent: 91, text: "Dining Out budget is at 91% (1 of 2)" }).word).toBe("See budget");
    expect(word({ kind: "bill", subject: "Rent", days_until: 3, text: "Rent due in 3 days" }).word).toBe("See bill");
    expect(word({ kind: "email", text: "7 receipts from email waiting for you" })).toMatchObject({ word: "Review", lead: "Waiting" });
    expect(word({ kind: "duplicates", text: "1 possible duplicate to check" })).toMatchObject({ word: "Review", lead: "Waiting" });
    expect(word({ kind: "prep", text: "2 things to sort before Tokyo" })).toMatchObject({ word: "Open trip", lead: "To do" });
    expect(word({ kind: "plan_hit", text: "NVDA reached its stop", when: "now" }).word).toBe("See plan");
    expect(word({ kind: "big_move", text: "AMD +5.4% today", when: "today" }).word).toBe("See stock");
    expect(word({ kind: "something_new" }).word).toBe("Open");
    expect(forToday({ trip: trip("upcoming", 1, 3) })[0].word).toBe("Open trip");
  });

  it("writes a trip row: the next plan while it is on, lodging or a start close by while it is coming", () => {
    expect(forToday({ trip: trip("ongoing"), tripNext: { text: "Check in at Hotel Kumo", time: "15:00" } })[0]).toMatchObject({
      title: "Check in at Hotel Kumo", sub: "Tokyo, from 15:00", word: "Open trip", when: "today", lead: "Today", link: "/travel/trips/t1",
    });
    expect(forToday({ trip: trip("ongoing"), tripNext: null })).toEqual([]);
    expect(forToday({ trip: trip("upcoming", 2) })[0]).toMatchObject({ title: "Tokyo still needs a place to stay", sub: "Starts in 12 days" });
    expect(forToday({ trip: trip("upcoming", 0, 1) })[0]).toMatchObject({ title: "Tokyo starts tomorrow" });
    // Far off and sorted out: nothing to do today.
    expect(forToday({ trip: trip("upcoming", 0, 12) })).toEqual([]);
  });

  it("puts what needs the person now first, then the trip and the market, then the rest in the server's order", () => {
    const rows = forToday({
      needs: [need({ text: "A soon" }), need({ text: "B now", when: "now" }), need({ text: "C today", when: "today" })],
      trip: trip("upcoming", 1),
      move: move(-5.1),
    });
    expect(rows.map((r) => r.title)).toEqual(["B now", "Tokyo still needs a place to stay", "NVDA is down 5.1% today", "A soon", "C today"]);
    expect(rows.find((r) => r.title === "C today")).toMatchObject({ word: "See bill", when: "today", lead: "Today" });
    expect(rows.find((r) => r.title === "B now")).toMatchObject({ word: "See bill", when: "now", sub: "Money" });
  });

  it("says when less is left to spend than the budget shows, and when paying what is due tips it over", () => {
    const plan = (over: object = {}): BudgetMonth =>
      ({
        currency: "SGD", total_out: sgd("2600"), left_to_spend: sgd("1100"), still_due_out: sgd("1300"), income: sgd("5000"),
        budget_left: sgd("1400"), spending_due: sgd("300"), budget_left_after_due: sgd("1100"), tighter: "left_to_spend",
        plan_warning: null, skipped: [], ...over,
      }) as BudgetMonth;
    const overall = budget("2000");
    const tight = forToday({ overall, plan: plan() });
    expect(tight).toHaveLength(1);
    expect(tight[0].sub).toMatch(/^Left to spend is SGD\s?1,100\.00 after what's still due, below the SGD\s?1,400\.00 budget left\.$/);
    const over = forToday({ overall, plan: plan({ tighter: "budget", spending_due: sgd("515.95"), budget_left: sgd("373.44"), budget_left_after_due: sgd("-142.51") }) });
    expect(over[0].sub).toMatch(/^Once the SGD\s?515\.95 still due is paid you'll be SGD\s?142\.51 over\.$/);
    // Nothing to add: the budget is the tighter one, there is no budget, or no plan.
    expect(forToday({ overall, plan: plan({ tighter: "budget" }) })).toEqual([]);
    expect(forToday({ plan: plan() })).toEqual([]);
    expect(forToday({ overall })).toEqual([]);
  });

  it("never says how many things there are", () => {
    const rows = forToday({ needs: [need(), need({ text: "Other" })], trip: trip("upcoming", 2), move: move(-5.1) });
    for (const r of rows) expect(`${r.title} ${r.sub ?? ""} ${r.word}`).not.toMatch(/\bthings?\b|\d+ (items|things)/);
  });
});


describe("For today's leads and meters", () => {
  const item = (over: Partial<FeedItem>): FeedItem => ({
    department: "accounting", kind: "bill", text: "x", link: "/accounting/budgets", urgent: false, when: "soon", actions: [], ...over,
  });
  const bill = (days: number) =>
    item({ text: `Rent (1,850.00 SGD) ${days === 1 ? "due tomorrow" : days === 0 ? "due today" : `due in ${days} days`}`, subject: "Rent", days_until: days, when: days <= 0 ? "now" : "soon" });
  const budget = (percent: number) =>
    item({
      kind: "budget", text: `Dining Out budget is at ${percent}% (341.80 SGD of 375.00 SGD)`, subject: "Dining Out", percent, urgent: percent >= 100, when: percent >= 100 ? "now" : "soon",
    });

  it("leads a bill with when it is due, in rust within a day, and keeps what it is as the title", () => {
    expect(forToday({ needs: [bill(1)] })[0]).toMatchObject({ lead: "Tomorrow", warn: true, title: "Rent (1,850.00 SGD)", sub: undefined });
    expect(forToday({ needs: [bill(3)] })[0]).toMatchObject({ lead: "In 3 days", warn: false, title: "Rent (1,850.00 SGD)" });
    expect(forToday({ needs: [bill(0)] })[0]).toMatchObject({ lead: "Today", warn: true });
    expect(forToday({ needs: [bill(-2)] })[0]).toMatchObject({ lead: "Overdue", warn: true });
  });

  it("gives a budget a meter in place of its figures", () => {
    const row = forToday({ needs: [budget(91)] })[0];
    expect(row).toMatchObject({ lead: "This month", title: "Dining Out budget is at 91%", meter: { percent: 91 } });
    expect(row.title).not.toMatch(/SGD/);
    expect(forToday({ needs: [budget(104)] })[0]).toMatchObject({ warn: true, meter: { percent: 104 } });
  });

  it("leads the rest by how soon, and a market row by its session", () => {
    expect(forToday({ needs: [item({ text: "2 receipts", when: "soon" }), item({ text: "A", when: "today" })] }).map((r) => r.lead)).toEqual(["To do", "Today"]);
    expect(forToday({ move: { symbol: "NVDA", percent: -8.2, session: "previous" } })[0]).toMatchObject({ lead: "Last close" });
    expect(forToday({ move: { symbol: "NVDA", percent: -8.2, session: "live" } })[0]).toMatchObject({ lead: "Today" });
  });
});

describe("primeLine", () => {
  const item = (over: Partial<FeedItem>): FeedItem => ({
    department: "accounting", kind: "bill", text: "x", link: "/", urgent: false, when: "soon", actions: [], ...over,
  });
  const rent = item({ text: "Rent (1,850.00 SGD) due tomorrow", subject: "Rent", days_until: 1 });
  const dining = item({ kind: "budget", text: "Dining Out budget is at 91% (1 of 2)", subject: "Dining Out", percent: 91 });

  it("puts a bill due within a day and a budget nearly spent ahead of the market", () => {
    const rows = forToday({ needs: [dining, rent], move: { symbol: "NVDA", percent: -8.2, session: "previous" } });
    expect(rows.map((r) => r.kind === "market")).toEqual([false, false, true]);
    expect(primeLine(rows)).toBe("Rent is due tomorrow and dining out is nearly spent.");
  });

  it("names the one or two most pressing things in a sentence", () => {
    expect(primeLine(forToday({ needs: [rent, dining] }))).toBe("Rent is due tomorrow and dining out is nearly spent.");
    expect(primeLine(forToday({ needs: [rent] }))).toBe("Rent is due tomorrow.");
    expect(primeLine(forToday({ needs: [item({ kind: "bill", text: "Visa due in 3 days", subject: "Visa", days_until: 3 }), rent] }))).toBe(
      "Rent is due tomorrow and Visa is due in 3 days.",
    );
  });

  it("says a budget is over, and uses the market and trip in their own words", () => {
    expect(primeLine(forToday({ needs: [item({ ...dining, percent: 104 })] }))).toBe("Dining out is over budget.");
    expect(primeLine(forToday({ move: { symbol: "NVDA", percent: -8.2, session: "previous" } }))).toBe("NVDA fell 8.2% in the last session.");
    expect(primeLine(forToday({ needs: [item({ kind: "budget", text: "Overall budget is at 90% (a of b)", subject: "Overall", percent: 90 })] }))).toBe(
      "The month's budget is nearly spent.",
    );
  });

  it("keeps two things the server worded as two sentences, never joined with 'and'", () => {
    const stop = item({ department: "investment", kind: "plan_hit", text: "NVDA reached its stop (182.40)", when: "now", urgent: true });
    const checkIn = item({ department: "travel", kind: "booking_soon", text: "Check in at Hotel Sakura today", when: "today" });
    expect(primeLine(forToday({ needs: [stop, checkIn] }))).toBe("NVDA reached its stop (182.40). Check in at Hotel Sakura today.");
    // One written here and one of the server's: still two sentences.
    expect(primeLine(forToday({ needs: [rent, checkIn] }))).toBe("Rent is due tomorrow. Check in at Hotel Sakura today.");
    // Two the server worded, a full stop already on one, and too long together: the first alone.
    const long = item({ text: "Look at the whole very long report about everything that changed this month, please." });
    expect(primeLine(forToday({ needs: [stop, long] }))).toBe("NVDA reached its stop (182.40).");
  });

  it("keeps a proper name's capital in the second clause, and drops the second clause when it runs long", () => {
    const rows = forToday({ needs: [item({ text: "Visa due in 3 days", subject: "Visa", days_until: 3 })], move: { symbol: "NVDA", percent: -8.2, session: "previous" } });
    expect(primeLine(rows)).toBe("NVDA fell 8.2% in the last session and Visa is due in 3 days.");
    const long = item({ text: "A very long sentence about something that needs to be looked at today at length, please" });
    expect(primeLine(forToday({ needs: [rent, long] }))).toBe("Rent is due tomorrow.");
  });

  it("is a calm plain line when nothing needs the person, and never narrates the screen", () => {
    expect(primeLine([])).toBe("Nothing needs you today.");
    expect(primeLine(forToday({ needs: [rent, dining] }))).not.toMatch(/below|things? need|\d+ (items|things)/i);
  });
});

describe("dayRibbon", () => {
  const sgd = (amount: string) => ({ amount, currency: "SGD" });
  const flow = (outs: string[], today: string): CashFlow => ({
    start: "2026-11-01", end: "2026-11-30", today, currency: "SGD",
    days: outs.map((o, i) => ({ day: `2026-11-${String(i + 1).padStart(2, "0")}`, money_in: sgd("0"), money_out: sgd(o), net: sgd("0"), expected: [], expected_net: sgd("0") })),
    logged_in: sgd("0"), logged_out: sgd("0"), expected_in: sgd("0"), expected_out: sgd("0"), unknown_amounts: 0, unconverted: [],
  });

  it("draws one bar a day up to today, to the dearest day's scale, with today's marked", () => {
    const r = dayRibbon(flow(["60", "260", "0", "130", "999"], "2026-11-04"))!;
    expect(r.bars.map((b) => b.day)).toEqual(["2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04"]);
    expect(r.bars.map((b) => b.share)).toEqual([60 / 260, 1, 0, 0.5]);
    expect(r.bars.map((b) => b.today)).toEqual([false, false, false, true]);
    expect(r.from).toBe("1 Nov");
  });

  it("says in words which day cost most", () => {
    expect(dayRibbon(flow(["60", "260", "10"], "2026-11-03"))!.alt).toBe("Spending each day this month; the most was 260 on 2 Nov.");
  });

  it("is left out with no spending, a single day or no data", () => {
    expect(dayRibbon(flow(["0", "0", "0"], "2026-11-03"))).toBeNull();
    expect(dayRibbon(flow(["50", "0"], "2026-11-01"))).toBeNull();
    expect(dayRibbon(undefined)).toBeNull();
  });
});
