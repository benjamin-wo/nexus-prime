import type { Budget, BudgetMonth, CashFlow, FeedItem, Money, Session, Today, TripDetail } from "./api";
import { DEPARTMENTS } from "./departments";
import { formatAmount, formatMoney } from "./format";

/** A run of a sentence: plain text, or a figure (set in Bricolage). */
export type Part = { text: string; hl?: boolean };

/** The biggest move among the stocks held, when it is big enough to be worth a line. */
export type MarketMove = {
  symbol: string;
  percent: number;
  session: Session;
  /** The trading day (New York, "2026-12-18") the figure belongs to: the close, when the session is not live. */
  day?: string;
};

/** A move this big, in percent, gets a row in For today. */
export const NOTABLE_MOVE = 3;

/** The held stock that moved most in the latest US session, if it moved by at least
 * `NOTABLE_MOVE` percent. */
export function notableMove(today?: Today | null): MarketMove | null {
  let best: MarketMove | null = null;
  for (const m of heldMoves(today)) if (!best || Math.abs(m.percent) > Math.abs(best.percent)) best = m;
  return best && Math.abs(best.percent) >= NOTABLE_MOVE ? best : null;
}

/** Every held stock in the latest session's movers, with the figure the Invest page shows for it and the day it
 * is from. */
export function heldMoves(today?: Today | null): MarketMove[] {
  const moves: MarketMove[] = [];
  for (const m of today?.movers ?? []) {
    const percent = Number(m.day_percent);
    if (!m.held || !Number.isFinite(percent)) continue;
    moves.push({ symbol: m.symbol, percent, session: today!.session, day: m.price_day || today!.day });
  }
  return moves;
}

export type BriefInput = {
  overall?: Budget;
  lastMonthToDate?: Money;
  trip?: TripDetail | null;
  /** What is next on the trip that is on today (the first plan still to come), when there is one. */
  tripNext?: { text: string; time: string | null } | null;
  needs?: FeedItem[];
  /** This month's plan: what's left to spend once what's still due is paid. */
  plan?: BudgetMonth;
  /** The biggest held mover of the latest session, when notable (see `notableMove`). */
  move?: MarketMove | null;
  /** Every held mover of the latest session: a "big move" the server already sent for one of these is not shown a
   * second time, and is told with this figure (see `heldMoves`). */
  moves?: MarketMove[];
  /** The moment it is, for naming a past close ("on Friday"). */
  now?: Date;
};

function money(amount: number, currency: string, whole = false): string {
  return formatAmount({ amount: String(amount), currency }, { whole });
}

/** How far through the month it is, 0 to 100, on the user's calendar. */
export function monthShare(timezone: string, now: Date = new Date()): number {
  const [y, m, d] = new Intl.DateTimeFormat("en-CA", { timeZone: timezone }).format(now).split("-").map(Number);
  return Math.round((d / new Date(Date.UTC(y, m, 0)).getUTCDate()) * 100);
}

export type Pace = {
  /** "Spending ahead of pace", "Spending on pace" or "Spending under pace"; only against a budget. */
  label?: string;
  /** Spending is running ahead of the month. */
  ahead?: boolean;
  /** The share of the overall budget used, when there is one. */
  used?: number;
  /** The share of the month gone, when there is a budget to set it beside. */
  gone?: number;
  detail: string;
};

/** How spending is going for the month: against the overall budget (the share used next
 * to the share of the month gone), else against last month by the same date. Null when
 * there is nothing to compare with. */
export function pace({
  overall,
  lastMonthToDate,
  timezone,
  now,
}: Pick<BriefInput, "overall" | "lastMonthToDate"> & { timezone: string; now?: Date }): Pace | null {
  if (overall) {
    const gone = monthShare(timezone, now);
    const used = overall.percent;
    const label = used > gone + 5 ? "Spending ahead of pace" : used < gone - 5 ? "Spending under pace" : "Spending on pace";
    return { label, ahead: used > gone + 5, used, gone, detail: `${used}% of your budget used, ${gone}% through the month` };
  }
  if (lastMonthToDate) return { detail: `Last month by now: ${formatMoney(lastMonthToDate)}` };
  return null;
}

const inZone = (timezone: string, now: Date) =>
  new Intl.DateTimeFormat("en-CA", { timeZone: timezone }).format(now).split("-").map(Number) as [number, number, number];

const monthName = (year: number, month: number) =>
  new Intl.DateTimeFormat("en", { month: "long", timeZone: "UTC" }).format(new Date(Date.UTC(year, month - 1, 1)));

/** "Sunday, 22 November": the Label over the headline. */
export function dateLabel(timezone: string, now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: timezone }).formatToParts(now);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("weekday")}, ${get("day")} ${get("month")}`;
}

export type Headline = {
  /** The key figure, always positive; the currency is not shown beside it. */
  figure: Money;
  /** Over the overall budget: the figure is the month's spending, in rose. */
  over: boolean;
  /** What the figure is: the first words of `sentence`. */
  kind: "left" | "spent";
  /** The Body sentence under the figure, with its figures marked. */
  sentence: Part[];
};

/** Home's headline, written in code from the user's own figures (never a model's words): what is left of the
 * overall budget for the month (else what was spent), what that comes to a day, and how the month compares with
 * last month by this date. Null until the month's spending is known. */
export function headline({
  spent,
  overall,
  lastMonthToDate,
  timezone,
  now = new Date(),
}: Pick<BriefInput, "overall" | "lastMonthToDate"> & { spent?: Money; timezone: string; now?: Date }): Headline | null {
  if (!spent) return null;
  const [year, month, day] = inZone(timezone, now);
  const thisMonth = monthName(year, month);
  const lastMonth = monthName(month === 1 ? year - 1 : year, month === 1 ? 12 : month - 1);
  const daysLeft = new Date(Date.UTC(year, month, 0)).getUTCDate() - day;
  const spentNow = Number(spent.amount);
  const cur = spent.currency;
  const fig = (n: number, whole = false): Part => ({ text: money(n, cur, whole), hl: true });

  // "1,364.70 less spent than by this time in October": only when last month's figure is known, in words.
  const diff = lastMonthToDate ? spentNow - Number(lastMonthToDate.amount) : 0;
  const compare = (shape: "spent-after" | "plain"): Part[] =>
    !lastMonthToDate || diff === 0
      ? []
      : shape === "spent-after"
        ? [fig(Math.abs(diff)), { text: ` ${diff < 0 ? "less" : "more"} spent than by this time in ${lastMonth}` }]
        : [fig(Math.abs(diff)), { text: ` ${diff < 0 ? "less" : "more"} than by this time in ${lastMonth}` }];

  if (overall) {
    const left = Number(overall.limit.amount) - spentNow;
    if (left < 0) {
      const sentence: Part[] = [{ text: `spent, over for ${thisMonth} by ` }, fig(-left)];
      const c = compare("spent-after");
      if (c.length) sentence.push({ text: ", and " }, ...c);
      sentence.push({ text: "." });
      return { figure: { amount: String(spentNow), currency: cur }, over: true, kind: "spent", sentence };
    }
    const sentence: Part[] = [{ text: `left for ${thisMonth}` }];
    // Left divided by the days still to come, in whole units of the home currency; not on the last day.
    const perDay = daysLeft > 0 ? Math.round(left / daysLeft) : 0;
    const c = compare("spent-after");
    if (perDay >= 1) {
      sentence.push({ text: ". About " }, fig(perDay, true), { text: ` a day for the next ${daysLeft === 1 ? "day" : `${daysLeft} days`}` });
      if (c.length) sentence.push({ text: ", and " }, ...c);
    } else if (c.length) sentence.push({ text: ", with " }, ...c);
    sentence.push({ text: "." });
    return { figure: { amount: String(left), currency: cur }, over: false, kind: "left", sentence };
  }
  const sentence: Part[] = [{ text: `spent in ${thisMonth}` }];
  const c = compare("plain");
  if (c.length) sentence.push({ text: ", " }, ...c);
  sentence.push({ text: "." });
  return { figure: spent, over: false, kind: "spent", sentence };
}


/** One row of For today: when, what, an optional meter and a muted line, and the word at its right. */
export type TodayRow = {
  key: string;
  kind: "market" | "trip" | "plan" | "need";
  title: string;
  sub?: string;
  /** The short verb at the right, for where the row goes: "See budget", "Open trip", "See stock", "Review". */
  word: string;
  /** How soon: `now` puts the word in the warning colour, `today` says Today quietly. */
  when: "now" | "today" | "soon";
  /** The short "when" that leads the row: "Tomorrow", "In 3 days", "This month", "Last session". */
  lead: string;
  /** Due within a day, or past a budget's limit: the lead is in the warning colour. */
  warn: boolean;
  /** A budget's share used, drawn as a thin meter under the title in place of its figures. */
  meter?: { percent: number; label: string };
  /** The row as a part of Prime's one line ("Rent is due tomorrow"), without its capital or full stop. */
  clause: string;
  /** Where the thing is settled. */
  link: string;
  /** The needs-you item behind it, whose actions settle it in place. */
  item?: FeedItem;
};

const daysWord = (days: number): string =>
  days < 0 ? "overdue" : days === 0 ? "due today" : days === 1 ? "due tomorrow" : `due in ${days} days`;

/** "Overdue", "Today", "Tomorrow", "In 3 days": the lead of a row about a day. */
function dayLead(days: number): string {
  return days < 0 ? "Overdue" : days === 0 ? "Today" : days === 1 ? "Tomorrow" : `In ${days} days`;
}

/** The short verb a row ends in, by what it is about: where tapping it goes. */
const WORDS: Record<string, string> = {
  budget: "See budget",
  trip_budget: "See budget",
  bill: "See bill",
  email: "Review",
  duplicates: "Review",
  missed_move: "Review",
  plan_hit: "See plan",
  big_move: "See stock",
  earnings: "See stock",
  booking: "Open trip",
  booking_soon: "Open trip",
  prep: "Open trip",
  settle_up: "Open trip",
  rate_watch: "Review",
  family_watch: "Review",
  travel_watch: "Review",
  weather_watch: "Review",
};
const wordFor = (kind: string): string => WORDS[kind] ?? "Open";

/** What a "soon" item with no date leads with: things waiting on the person to look at them (receipts, a possible
 * duplicate) are "Waiting"; the rest is "To do". */
const WAITING = new Set(["email", "duplicates", "missed_move"]);

/** A category's name inside a sentence: "Dining Out" reads "dining out"; a name with a capital or a digit inside
 * ("NVDA", "Citi PremierMiles") stays as it is. */
const inSentence = (name: string): string => (/^[A-Z][a-z]+( [A-Z][a-z]+)*$/.test(name) ? name.toLowerCase() : name);

/** One needs-you item as a row: its lead (when), title, optional meter and its clause for Prime's line. The API's
 * data fields (`days_until`, `percent`, `subject`) are used when it sends them; otherwise the sentence stays as it
 * is and the lead says only how soon. */
function needRow(item: FeedItem): TodayRow {
  const label = DEPARTMENTS.find((d) => d.name === item.department)?.label;
  const { subject, days_until: days, percent } = item;
  let title = item.text;
  let lead = item.when === "soon" ? (WAITING.has(item.kind) ? "Waiting" : "To do") : "Today";
  let clause = item.text;
  let meter: TodayRow["meter"];
  let warn = item.when === "now";
  let sub = label;
  if (["family_watch","travel_watch","weather_watch"].includes(item.kind)) {
    lead = "Radar";
    clause = item.kind === "family_watch" ? "a plan overlaps family time" :
      item.kind === "travel_watch" ? "your travel plans need a check" : "the forecast may affect your plans";
    sub = undefined;
  } else if (item.kind === "rate_watch") {
    lead = "Radar";
    clause = `the ${subject ?? "trip"} exchange rate meets your target before fees`;
    sub = undefined;
  } else if (subject && days != null) {
    // The lead says when, so the title keeps what it is ("Rent (1,800.00 SGD)").
    title = item.text.replace(/\s+(?:due (?:today|tomorrow|in \d+ days)|overdue)$/, "");
    lead = dayLead(days);
    warn = warn || days <= 1;
    clause = `${subject} is ${daysWord(days)}`;
    sub = undefined;
  } else if (subject && percent != null) {
    // The meter says the figures, so the title keeps only "Dining Out budget is at 91%".
    title = item.text.replace(/\s*\(.*\)$/, "");
    lead = item.kind === "trip_budget" ? "On the trip" : "This month";
    warn = warn || percent >= 100;
    const what = item.kind === "trip_budget" ? `${subject} budget` : subject === "Overall" ? "The month's budget" : inSentence(subject);
    clause = percent >= 100 ? `${what} is over${/budget$/.test(what) ? "" : " budget"}` : `${what} is nearly spent`;
    meter = { percent, label: `${subject} budget used` };
    sub = undefined;
  }
  return {
    key: `need:${item.kind}:${item.text}`,
    kind: "need",
    title,
    sub,
    word: wordFor(item.kind),
    when: item.when,
    lead,
    warn,
    meter,
    clause,
    link: item.link,
    item,
  };
}

/** Prime's one line above Today's headline: a short sentence from the first one or two rows (the most pressing),
 * written in code from what Today already knows, never a model's words. "Rent is due tomorrow and dining is
 * nearly spent." With nothing for today it is a plain line. It names the things; it never counts them or
 * points at the screen. */
export function primeLine(rows: TodayRow[]): string {
  if (rows.length === 0) return "Nothing needs you today.";
  const [first, second] = rows;
  const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
  // Within a sentence a plain word loses its capital; a name or acronym ("NVDA", "MSFT") keeps it.
  const low = (s: string) => (/^[A-Z][a-z]/.test(s) ? s.charAt(0).toLowerCase() + s.slice(1) : s);
  // A clause is a sentence's end ("is due tomorrow") only when it was written here; one that is the server's own
  // words ("NVDA reached its stop (182.40)", "Check in at Hotel Sakura today") is whole as it is.
  const whole = (r: TodayRow) => r.item !== undefined && r.clause === r.item.text;
  const sentence = (r: TodayRow) => `${cap(r.clause).replace(/[.!?]+$/, "")}.`;
  const one = sentence(first);
  if (!second) return one;
  // Mixed kinds read as two sentences, never "X and check in at Y".
  if (whole(first) || whole(second)) {
    const separate = `${one} ${sentence(second)}`;
    return separate.length <= 96 ? separate : one;
  }
  // A bill's name ("Visa") is a name: it keeps its capital after "and".
  const two = `${cap(first.clause)} and ${second.item?.days_until != null ? second.clause : low(second.clause)}.`;
  return two.length <= 96 ? two : one;
}

const weekday = (day: string) =>
  new Intl.DateTimeFormat("en", { weekday: "long", timeZone: "UTC" }).format(new Date(`${day}T00:00:00Z`));

/** When a past close was: "on Friday" within the last week, else "on 4 Dec"; "in the last session" when the data
 * carries no day. */
function onDay(day: string | undefined, now: Date): string {
  if (!day) return "in the last session";
  const ago = (Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()) - Date.parse(`${day}T00:00:00Z`)) / 86400000;
  return `on ${ago >= 0 && ago < 7 ? weekday(day) : dayName(day)}`;
}

/** A stock's move as a row: "NVDA is down 5.1% today" while the market is open, "rose 4.4% today" once it has
 * closed, and on a day it is closed (a weekend) "rose 7.56% on Friday". The figure is the Invest page's own. */
function marketRow(move: MarketMove, now: Date): TodayRow {
  const down = move.percent < 0;
  const shown = `${Math.abs(move.percent).toLocaleString("en", { maximumFractionDigits: 2 })}%`;
  const title =
    move.session === "live"
      ? `${move.symbol} is ${down ? "down" : "up"} ${shown} today`
      : `${move.symbol} ${down ? "fell" : "rose"} ${shown} ${move.session === "closed_today" ? "today" : onDay(move.day, now)}`;
  return {
    key: `market:${move.symbol}`,
    kind: "market",
    title,
    sub: "One of your holdings",
    word: "See stock",
    when: "soon",
    lead: move.session === "previous" ? "Last close" : "Today",
    warn: false,
    clause: title,
    link: `/investment/stocks/${move.symbol}`,
  };
}

/** For today, written in code from the user's own figures: a need that is urgent (or due within a day, or a budget nearly spent), the trip, a notable move in the
 * stocks held, a tighter plan than the budget says, then everything else that needs the person, in the order the
 * server gave. A row says what it is; none counts how many things there are. */
export function forToday({ trip, tripNext, needs, plan, overall, move, moves, now = new Date() }: BriefInput): TodayRow[] {
  const urgent: TodayRow[] = [];
  const pressing: TodayRow[] = [];
  const later: TodayRow[] = [];
  // A stock is one row, with the figure the Invest page shows for it. The server's own "big move" item for it
  // ("CRWV +5.4% today") was written when the alert fired, so it goes when the latest session has the stock.
  const known = new Map<string, MarketMove>();
  for (const m of [...(moves ?? []), ...(move ? [move] : [])]) known.set(m.symbol, m);
  const marketMoves: MarketMove[] = move ? [move] : [];
  for (const item of needs ?? []) {
    const symbol = item.kind === "big_move" ? item.link.split("/").pop() : undefined;
    const seen = symbol ? known.get(symbol) : undefined;
    if (seen) {
      if (!marketMoves.some((m) => m.symbol === seen.symbol)) marketMoves.push(seen);
      continue;
    }
    const row = needRow(item);
    // Ahead of the trip and the market: what is urgent, a bill due within a day and a budget nearly spent.
    (item.when === "now" ? urgent : row.warn || row.meter ? pressing : later).push(row);
  }
  // A bill due within a day comes before a budget nearly spent (each in the server's order).
  pressing.sort((a, b) => Number(b.meter === undefined) - Number(a.meter === undefined));
  const rows: TodayRow[] = [...urgent, ...pressing];

  if (trip && trip.trip.status !== "finished") {
    const t = trip.trip;
    const link = `/travel/trips/${t.id}`;
    if (t.status === "ongoing") {
      if (tripNext)
        rows.push({
          key: "trip",
          kind: "trip",
          title: tripNext.text,
          sub: `${t.destination}${tripNext.time ? `, from ${tripNext.time}` : ""}`,
          word: "Open trip",
          when: "today",
          lead: "Today",
          warn: false,
          clause: `next in ${t.destination} is ${tripNext.text}`,
          link,
        });
    } else {
      const gaps = trip.ready.nights_without_stay.length;
      const starts = t.days_until === 1 ? "tomorrow" : `in ${t.days_until} days`;
      const lead = dayLead(t.days_until);
      const warn = t.days_until <= 1;
      if (gaps > 0)
        rows.push({ key: "trip", kind: "trip", title: `${t.destination} still needs a place to stay`, sub: `Starts ${starts}`, word: "Open trip", when: "soon", lead, warn, clause: `${t.destination} still needs a place to stay`, link });
      else if (t.days_until <= 7 && !needs?.some((item) => item.link.startsWith(link + "?") && item.kind.endsWith("_watch")))
        rows.push({ key: "trip", kind: "trip", title: `${t.destination} starts ${starts}`, sub: "Your next trip", word: "Open trip", when: "soon", lead, warn, clause: `${t.destination} starts ${starts}`, link });
    }
  }

  for (const m of marketMoves) rows.push(marketRow(m, now));

  // Only worth a row when the budget on its own would mislead: less is really left to spend than it says, or
  // the bills still due take it from left to over.
  if (overall && plan?.budget_left) {
    if (plan.tighter === "left_to_spend" && Number(plan.left_to_spend.amount) < Number(plan.budget_left.amount))
      rows.push({
        key: "plan",
        kind: "plan",
        title: "Less to spend than your budget says",
        sub: `Left to spend is ${formatMoney(plan.left_to_spend)} after what's still due, below the ${formatMoney(plan.budget_left)} budget left.`,
        word: "See budget",
        when: "soon",
        lead: "This month",
        warn: false,
        clause: "Less to spend than your budget says",
        link: "/accounting/budgets",
      });
    else if (
      plan.tighter === "budget" &&
      plan.budget_left_after_due &&
      Number(plan.budget_left.amount) >= 0 &&
      Number(plan.budget_left_after_due.amount) < 0
    )
      rows.push({
        key: "plan",
        kind: "plan",
        title: "Bills still due take you over budget",
        sub: `Once the ${formatMoney(plan.spending_due)} still due is paid you'll be ${formatMoney({ ...plan.budget_left_after_due, amount: String(-Number(plan.budget_left_after_due.amount)) })} over.`,
        word: "See budget",
        when: "soon",
        lead: "This month",
        warn: false,
        clause: "Bills still due take you over budget",
        link: "/accounting/budgets",
      });
  }
  return [...rows, ...later];
}


/** One thin bar of the day ribbon. */
export type RibbonBar = { day: string; amount: number; /** 0 to 1 of the tallest day. */ share: number; today: boolean };

export type Ribbon = {
  bars: RibbonBar[];
  /** The first day's label ("1 Nov"); the last is "Today". */
  from: string;
  /** What the ribbon says, for a screen reader. */
  alt: string;
};

const dayName = (iso: string) =>
  new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" }).format(new Date(`${iso}T00:00:00Z`));

/** The month so far, one bar per day up to today, from the cash flow's logged money out. Null until there are two
 * days and some spending to draw. The text alternative says the one thing the shape adds: the day that cost most. */
export function dayRibbon(flow?: CashFlow | null): Ribbon | null {
  if (!flow) return null;
  const days = flow.days.filter((d) => d.day <= flow.today).map((d) => ({ day: d.day, amount: Number(d.money_out.amount) || 0 }));
  const top = days.reduce((best, d) => (d.amount > best.amount ? d : best), days[0] ?? { day: "", amount: 0 });
  if (days.length < 2 || top.amount <= 0) return null;
  const bars = days.map((d) => ({ ...d, share: d.amount / top.amount, today: d.day === flow.today }));
  const most = formatAmount({ amount: String(top.amount), currency: flow.currency }, { whole: true });
  return {
    bars,
    from: dayName(days[0].day),
    alt: `Spending each day this month; the most was ${most} on ${dayName(top.day)}.`,
  };
}
