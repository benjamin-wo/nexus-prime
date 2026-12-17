import type { Money, PriceKind, Transaction } from "./api";

export type MoneyOptions = {
  /** No decimals, for figures that are whole numbers ("SGD 4,602"). */
  whole?: boolean;
};

function moneyFormat(currency: string, whole: boolean | undefined): Intl.NumberFormat {
  // Always the ISO code ("USD 33.80", never "$33.80"): symbols are ambiguous,
  // and many currencies here share "$".
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency,
    currencyDisplay: "code",
    ...(whole ? { minimumFractionDigits: 0, maximumFractionDigits: 0 } : {}),
  });
}

function show(money: Money, whole: boolean | undefined): string {
  const value = Number(money.amount);
  try {
    return moneyFormat(money.currency, whole).format(value);
  } catch {
    return `${whole ? Math.round(value) : value.toFixed(2)} ${money.currency}`;
  }
}

export const formatMoney = (money: Money): string => show(money, false);

/** For figures that are whole numbers at the source: "SGD 6,760". */
export const formatWholeMoney = (money: Money): string => show(money, true);

/** The figure alone, with no currency beside it ("1,842.60"), for a headline whose words say what it is. */
export function formatAmount(money: Money, opts: MoneyOptions = {}): string {
  const value = Number(money.amount);
  try {
    return moneyFormat(money.currency, opts.whole)
      .formatToParts(value)
      .filter((p) => p.type !== "currency" && p.type !== "literal")
      .map((p) => p.value)
      .join("");
  } catch {
    return opts.whole ? String(Math.round(value)) : value.toFixed(2);
  }
}

/** A range with the currency once and an en dash: "SGD 4,602–6,760". One amount when both ends
 * are the same; "SGD 90.00 – USD 70.00" when the currencies differ. */
export function formatRange(lo: Money, hi: Money, opts?: MoneyOptions): string {
  if (lo.currency !== hi.currency) return `${show(lo, opts?.whole)} – ${show(hi, opts?.whole)}`;
  try {
    const format = moneyFormat(lo.currency, opts?.whole);
    const numbers = (m: Money) =>
      format
        .formatToParts(Number(m.amount))
        .filter((p) => p.type !== "currency" && p.type !== "literal")
        .map((p) => p.value)
        .join("");
    const low = numbers(lo);
    const high = numbers(hi);
    if (low === high) return format.format(Number(lo.amount));
    // Keep the first amount as the locale writes it and swap its number for "lo–hi".
    let placed = false;
    return format
      .formatToParts(Number(lo.amount))
      .map((p) => {
        if (p.type === "currency" || p.type === "literal") return p.value;
        if (placed) return "";
        placed = true;
        return `${low}–${high}`;
      })
      .join("");
  } catch {
    return `${show(lo, opts?.whole)} – ${show(hi, opts?.whole)}`;
  }
}

/** A foreign amount followed by what it is at home: "JPY 2,000 · SGD 18.00". Just the amount
 * when there is no home figure or it is in the same currency. */
export function formatWithHome(amount: Money, home: Money | null | undefined): string {
  const text = formatMoney(amount);
  return home && home.currency !== amount.currency ? `${text} · ${formatMoney(home)}` : text;
}

/** Where a transfer went: "→ IBKR" from the main account, "Savings → Main account" from anywhere else. */
export function moveLabel(tx: Pick<Transaction, "from_wallet" | "to_wallet">): string {
  const { from_wallet: from, to_wallet: to } = tx;
  if (!to) return "Transfer";
  return !from || from.kind === "spending" ? `→ ${to.name}` : `${from.name} → ${to.name}`;
}

/** What a ledger row is called: its counterparty, else "Salary" or "Income" for money in
 * (a salary logged without a payer is noted "Salary"), a transfer's route, or "No merchant". */
export function txName(
  tx: Pick<Transaction, "counterparty" | "direction" | "notes" | "from_wallet" | "to_wallet">,
): string {
  if (tx.counterparty) return tx.counterparty;
  if (tx.direction === "move") return moveLabel(tx);
  if (tx.direction === "in") return tx.notes?.trim().toLowerCase() === "salary" ? "Salary" : "Income";
  return "No merchant";
}

export function formatDate(iso: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric", timeZone }).format(
    new Date(iso),
  );
}

/** Day and month only ("25 Sep"), for tight spaces. */
export function formatShortDate(iso: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", timeZone }).format(new Date(iso));
}

/** YYYY-MM-DD of an instant in the user's timezone (for date inputs). */
export function isoDay(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone }).format(new Date(iso));
}

/** The day before or after a YYYY-MM-DD, by the calendar (no clock, so no daylight-saving slip). */
export function shiftDay(day: string, by: number): string {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + by);
  return date.toISOString().slice(0, 10);
}

/** "Today" or "Yesterday" for those two days (both YYYY-MM-DD, in the user's timezone), else null. */
export function relativeDay(day: string, today: string): "Today" | "Yesterday" | null {
  if (day === today) return "Today";
  if (day === shiftDay(today, -1)) return "Yesterday";
  return null;
}

/** A day's heading: Today, Yesterday, then "Mon, Nov 9", with the year once it isn't this one ("Mon, Nov 9, 2025"). */
export function dayHeading(day: string, today: string): string {
  return (
    relativeDay(day, today) ??
    new Intl.DateTimeFormat(undefined, {
      weekday: "short",
      month: "short",
      day: "numeric",
      year: day.slice(0, 4) === today.slice(0, 4) ? undefined : "numeric",
      timeZone: "UTC",
    }).format(new Date(`${day}T00:00:00Z`))
  );
}

/** A signed change: "+USD 12.30", "−SGD 4.00". */
export function formatChange(money: Money): string {
  const value = Number(money.amount);
  const text = formatMoney({ ...money, amount: String(Math.abs(value)) });
  return value > 0 ? `+${text}` : value < 0 ? `−${text}` : text;
}

/** A signed percentage: "+4.2%", "−0.8%". */
export function formatPercent(percent: string): string {
  const value = Number(percent);
  const text = `${Math.abs(value).toLocaleString(undefined, { maximumFractionDigits: 2 })}%`;
  return value > 0 ? `+${text}` : value < 0 ? `−${text}` : text;
}

/** A clock time in the browser's timezone, short and lowercase: "10:42pm", or "22:42" where the
 * locale uses 24 hours. */
export function formatClock(iso: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit", timeZone })
    .format(new Date(iso))
    .replace(/[\s\u202f]*([ap])\.?m\.?$/i, (_, half: string) => `${half.toLowerCase()}m`);
}

/** When a price is from: "Live · 10:42pm", "Close (provisional) · 4:00am" (the day's last price
 * until the official close arrives) or "Close of Fri 17 Oct". Times are in the browser's timezone;
 * `day` is the trading day. */
export function priceWhen(kind: PriceKind | null, at: string | null, day: string | null, timeZone?: string): string {
  const clock = at ? ` · ${formatClock(at, timeZone)}` : "";
  if (kind === "live") return `Live${clock}`;
  if (kind === "provisional_close") return `Close (provisional)${clock}`;
  if (!day) return "Close";
  const date = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
  return `Close of ${date.format(new Date(day))}`;
}

/** The dates a cover holds: "2–9 Dec", "28 Nov – 3 Dec", "2 Dec", "from 2 Dec" or "until 9 Dec". */
export function coverDates(starts: string | null, ends: string | null): string {
  const parts = (iso: string) => {
    const p = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }).formatToParts(new Date(`${iso}T00:00:00Z`));
    const get = (type: string) => p.find((x) => x.type === type)?.value ?? "";
    return { day: get("day"), month: get("month"), year: get("year") };
  };
  if (starts && ends) {
    if (starts === ends) return `${parts(starts).day} ${parts(starts).month}`;
    const a = parts(starts);
    const b = parts(ends);
    if (a.month === b.month && a.year === b.year) return `${a.day}–${b.day} ${b.month}`;
    return `${a.day} ${a.month} – ${b.day} ${b.month}`;
  }
  if (starts) return `from ${parts(starts).day} ${parts(starts).month}`;
  if (ends) return `until ${parts(ends).day} ${parts(ends).month}`;
  return "";
}
