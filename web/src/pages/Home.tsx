import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type CSSProperties, useState } from "react";

import {
  api,
  type Budget,
  type BudgetMonth,
  type CashFlow,
  type FeedAction,
  type FeedItem,
  type Me,
  type NotificationEntry,
  type Portfolio,
  type Run,
  type Spending,
  type Summary,
  type Today,
  type TripDetail,
} from "../api";
import { dateLabel, dayRibbon, forToday, headline, heldMoves, notableMove, pace, primeLine, type Ribbon, type TodayRow } from "../brief";
import { GetStarted } from "../components/GetStarted";
import { Icon } from "../components/Icon";
import { LoadError } from "../components/LoadError";
import { NexusMark } from "../components/NexusMark";
import { Toast } from "../components/Toast";
import { Button, ButtonLink, Row, RowList, Section } from "../components/ui";
import { formatAmount } from "../format";
import { livePolling } from "../prices";
import { Roll } from "../motion";
import { clock, dayLines, MoneyGlance, nextToday, PortfolioGlance, TripGlance, tripDay, TripMode } from "./HomeCards";

import "./home.css";

const RUNNING = new Set<Run["status"]>(["queued", "running"]);

/** One piece of research: its title, how far it has got, a thin bar and, while it runs, Cancel. */
function RunItem({ run, onCancel }: { run: Run; onCancel: (run: Run) => void }) {
  const going = RUNNING.has(run.status);
  const share = run.steps_total ? Math.round((run.steps_done / run.steps_total) * 100) : 0;
  return (
    <li className="row-item run-item">
      <span className="row-text">
        <span className="row-title">{run.title}</span>
        <span className="row-sub">
          {going
            ? `${run.steps_done}/${run.steps_total} · ${run.progress}`
            : run.status === "failed"
              ? `Couldn't finish: ${run.error ?? "something went wrong"}`
              : run.status === "done"
                ? "Done"
                : "Cancelled"}
        </span>
        {going && (
          <span
            className="run-bar"
            role="progressbar"
            aria-label={`${run.title} progress`}
            aria-valuenow={share}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <span style={{ width: `${share}%` }} />
          </span>
        )}
      </span>
      {going && (
        <Button variant="text" size="sm" onClick={() => onCancel(run)}>
          Cancel
        </Button>
      )}
    </li>
  );
}

/** The month so far, one thin bar a day: today's in ink, the rest quiet, growing in from the bottom. It gives the
 * month its shape; the one thing it adds in words (the dearest day) is its text alternative. */
function DayRibbon({ ribbon }: { ribbon: Ribbon }) {
  return (
    <div className="day-ribbon">
      <div className="ribbon" role="img" aria-label={ribbon.alt}>
        {ribbon.bars.map((b, i) => (
          <i
            key={b.day}
            className={b.today ? "is-today" : undefined}
            style={{ height: `${Math.max(6, Math.round(b.share * 100))}%`, animationDelay: `${i * 18}ms` }}
          />
        ))}
      </div>
      <p className="ribbon-labels" aria-hidden="true">
        <span>{ribbon.from}</span>
        <span>Today</span>
      </p>
    </div>
  );
}

function DailyBrief({ date, prime, bell, onLog }: {
  date: string;
  prime: string | null;
  bell: boolean;
  onLog: () => void;
}) {
  return (
    <section className="home-head" aria-label="Daily brief">
      <div className="home-label">
        <p className="home-date">{date}</p>
        <div className="home-label-actions">
          {/* A quick manual entry for when there's no time to chat. */}
          <Button variant="text" aria-label="Log expense" onClick={onLog}>
            Log
          </Button>
          <ButtonLink variant="text" to="/settings">
            Settings
          </ButtonLink>
          {bell && (
            <ButtonLink variant="text" to="/settings/notifications" aria-label="Notifications" title="Notifications">
              <Icon name="bell" />
            </ButtonLink>
          )}
        </div>
      </div>
      <div className="brief-lead">
        <div>
          <h1>Today</h1>
          {prime && (
            <p className="home-prime">
              <NexusMark size={18} state="idle" />
              <span>{prime}</span>
            </p>
          )}
        </div>
        <svg className="brief-hills" viewBox="0 0 270 112" aria-hidden="true" fill="none">
          <circle cx="166" cy="36" r="24" fill="var(--pal-earth-ochre)" />
          <path d="M2 90 Q68 55 101 60 Q145 67 186 43 Q223 24 268 42 L268 90Z" fill="currentColor" opacity=".13" />
          <path d="M17 91 Q80 52 117 73 T212 71 Q245 61 268 73 L268 91Z" fill="currentColor" opacity=".24" />
          <g stroke="currentColor" strokeWidth="1.5" strokeLinecap="round">
            <path d="M1 91 H268 M42 98 H119 M140 98 H228 M114 105 H149 M84 35 q6 -1 9 4 q2 -5 8 -6 M107 24 q5 0 7 3 q2 -4 7 -5" />
            <path d="M2 90 Q68 55 101 60 Q145 67 186 43 Q223 24 268 42" />
            <path d="M21 91 Q63 71 114 84 T210 83 Q245 73 268 78" />
          </g>
          <g fill="currentColor">
            <path d="M205 82 l9 -40 9 37 M219 79 l7 -29 7 28 M48 82 l6 -24 6 23" />
          </g>
        </svg>
      </div>
    </section>
  );
}

function MonthSummary({ hl, ribbon, query }: {
  hl: ReturnType<typeof headline>;
  ribbon: Ribbon | null;
  query: { isError: boolean; isFetching: boolean; refetch: () => unknown };
}) {
  return (
    <section className="home-month" aria-label="This month">
      <p className={`home-figure${hl?.over ? " is-over" : ""}`}>
        {hl && <span className="sr-only">{hl.figure.currency} </span>}
        <Roll id="home-headline" value={hl ? formatAmount(hl.figure) : query.isError ? "–" : "…"} />
      </p>
      {query.isError && !hl ? (
        <LoadError message="Couldn't load this month's spending." query={query} />
      ) : (
        hl && (
          <p className="home-sentence">
            {hl.sentence.map((p, i) =>
              p.hl ? (
                <span key={i} className="home-num">
                  {p.text}
                </span>
              ) : (
                <span key={i}>{p.text}</span>
              ),
            )}
          </p>
        )
      )}
      {ribbon && <DayRibbon ribbon={ribbon} />}
    </section>
  );
}

/** What an action's response says in words (marking a bill paid says what was logged), if anything. */
function messageOf(response: unknown): string | undefined {
  if (typeof response !== "object" || response === null) return undefined;
  const { message } = response as { message?: unknown };
  return typeof message === "string" && message !== "" ? message : undefined;
}

/** One row of For today: a short "when" leads it (rust when it is due within a day), then the title with a muted
 * line or, for a budget, a thin meter, and at the trailing edge, on the same row, its actions: the first as a
 * compact pill that settles it here, any other as a quiet text button. A row with no action ends in a short verb for where it goes ("See budget", "Open trip"). It
 * links to where the thing is settled. Each button calls the API as given (with its body, if it has one), then
 * everything it may have changed is fetched again, and what the API said is passed on to be shown. */
function TodayItem({ row, onSettled }: { row: TodayRow; onSettled: (message?: string) => void }) {
  const actions = row.item?.actions ?? [];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: FeedAction) {
    setBusy(true);
    setError(null);
    try {
      const done = await api<unknown>(action.path, {
        method: action.method,
        body: action.body ?? undefined,
      });
      onSettled(messageOf(done));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't do that");
    } finally {
      setBusy(false);
    }
  }

  const lead = <span className={`today-when is-${row.when}${row.warn ? " is-warn" : ""}`}>{row.lead}</span>;
  const meter = row.meter && (
    <span
      className={`today-meter${row.meter.percent >= 100 ? " is-over" : ""}`}
      role="meter"
      aria-label={row.meter.label}
      aria-valuenow={Math.min(row.meter.percent, 100)}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <span style={{ "--used": Math.min(100, row.meter.percent) / 100 } as CSSProperties} />
    </span>
  );
  const sub = meter ?? row.sub;

  if (actions.length === 0)
    return (
      <Row
        className="today-row"
        to={row.link}
        lead={lead}
        title={row.title}
        sub={sub}
        trailing={<span className={`today-word is-${row.when}`}>{row.word}</span>}
      />
    );
  const [first, ...others] = actions;
  return (
    <Row
      className={`today-row${actions.length > 1 ? " today-multi" : ""}`}
      to={row.link}
      lead={lead}
      title={row.title}
      sub={sub}
      actions={
        <Button
          variant="primary"
          size="xs"
          className={`today-word is-${row.when}`}
          disabled={busy}
          onClick={() => void run(first)}
        >
          {first.label}
        </Button>
      }
    >
      {(others.length > 0 || error) && (
        <>
          {/* Any other action sits under the title, quiet, still on the row: the pill alone keeps the title wide. */}
          {others.length > 0 && (
            <span className="today-secondary">
              {others.map((a) => (
                <Button key={a.key} variant="text" size="xs" className="today-quiet" disabled={busy} onClick={() => void run(a)}>
                  {a.label}
                </Button>
              ))}
            </span>
          )}
          {error && (
            <p className="error-text today-error" role="alert">
              {error}
            </p>
          )}
        </>
      )}
    </Row>
  );
}

/** How many rows For today shows before "See all". */
export const TODAY_SHOWN = 5;

function ForToday({
  rows,
  feed,
  onSettled,
}: {
  rows: TodayRow[];
  feed: { data?: FeedItem[]; isLoading: boolean; isError: boolean; isFetching: boolean; refetch: () => unknown };
  onSettled: (message?: string) => void;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, TODAY_SHOWN);
  return (
    <Section
      id="for-today"
      title="For today"
      action={
        rows.length > TODAY_SHOWN ? (
          <Button variant="text" size="sm" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? "Show fewer" : `See all ${rows.length}`}
          </Button>
        ) : undefined
      }
    >
      {shown.length > 0 && (
        <RowList>
          {shown.map((row) => (
            <TodayItem key={row.key} row={row} onSettled={onSettled} />
          ))}
        </RowList>
      )}
      {feed.isLoading && <p className="state">Loading…</p>}
      {feed.isError && <LoadError message="Couldn't load what's for today." query={feed} />}
      {feed.data && rows.length === 0 && <p className="state">Nothing for today.</p>}
    </Section>
  );
}

/** The front desk, as a Today page: the month's headline, what is for today, the first-steps guide while it's
 * unfinished, and at a glance the month's money, the portfolio and the next trip. While a trip is on, its day leads. */
export function Home({ me, onLog }: { me: Me; onLog: () => void }) {
  const client = useQueryClient();
  const feed = useQuery({
    queryKey: ["home"],
    queryFn: () => api<FeedItem[]>("/home"),
  });
  const runs = useQuery({
    queryKey: ["runs"],
    queryFn: () => api<Run[]>("/runs"),
    // While something is running, keep its progress fresh.
    refetchInterval: (query) =>
      query.state.data?.some((r) => RUNNING.has(r.status)) ? 5000 : false,
  });
  const summaryQuery = useQuery({
    queryKey: ["summary"],
    queryFn: () => api<Summary>("/summary"),
  });
  const summary = summaryQuery.data;
  const spendingQuery = useQuery({
    queryKey: ["spending-months"],
    queryFn: () => api<Spending>("/spending/months"),
  });
  const spending = spendingQuery.data;
  const budgetsQuery = useQuery({
    queryKey: ["budgets"],
    queryFn: () => api<Budget[]>("/budgets"),
  });
  const budgets = budgetsQuery.data;
  const plan = useQuery({
    queryKey: ["budgets", "month"],
    queryFn: () => api<BudgetMonth>("/budgets/month"),
  }).data;
  const portfolioQuery = useQuery({
    queryKey: ["investments"],
    queryFn: () => api<Portfolio>("/investments"),
    // Every minute while the portfolio's prices are live and the page is in view.
    refetchInterval: (query) => livePolling(query.state.data?.totals.price_kind),
  });
  const portfolio = portfolioQuery.data;
  // The latest session's movers, for For today's one row about the market.
  const session = useQuery({
    queryKey: ["investments", "today"],
    queryFn: () => api<Today>("/investments/today"),
    refetchInterval: (query) => livePolling(query.state.data?.session === "live" ? "live" : null),
  }).data;
  // This month day by day (the Cash flow page's own query): the ribbon draws what was spent each day up to today.
  const flow = useQuery({
    queryKey: ["cashflow", null],
    queryFn: () => api<CashFlow>("/cashflow"),
  }).data;
  const trip = useQuery({
    queryKey: ["next-trip"],
    queryFn: () => api<TripDetail | null>("/travel/next"),
  });
  // The bell is there only when Nexus has sent something to read (the last 30 days).
  const history = useQuery({
    queryKey: ["notification-history"],
    queryFn: () => api<NotificationEntry[]>("/notifications/history"),
  }).data;

  const overall = budgets?.find((b) => b.category_id === null);
  const spent = summary?.totals.find((t) => t.direction === "out")?.total;
  const timezone = me.user.timezone;
  const hl = headline({ spent, overall, lastMonthToDate: spending?.last_month_to_date, timezone });
  const detail = trip.data;
  const tripOn = detail && detail.trip.status === "ongoing" ? detail : null;
  const tripNext = tripOn ? nextToday(dayLines(tripOn, tripDay(tripOn.trip)), clock(timezone)) : null;
  const rows = forToday({ trip: detail, tripNext, needs: feed.data, overall, plan, move: notableMove(session), moves: heldMoves(session) });

  // Prime's line waits for what it is made from, so it never says "Nothing needs you" and then changes its mind.
  const prime = feed.data && !trip.isLoading ? primeLine(rows) : null;

  async function cancel(run: Run) {
    await api(`/runs/${run.id}/cancel`, { method: "POST" }).catch(
      () => undefined,
    );
    void client.invalidateQueries({ queryKey: ["runs"] });
  }

  // A button on a For today row may have logged, skipped or merged something: refresh what
  // shows it, here and on the other pages ("transactions" also holds the ledger's possible
  // duplicates; "email" is the Email page). What the API said (what a bill's payment logged) is
  // shown for a moment, as the row it was about is gone.
  const [notice, setNotice] = useState<string | null>(null);
  function settled(message?: string) {
    for (const key of ["home", "transactions", "email", "bills", "budgets", "summary", "spending-months", "cashflow"])
      void client.invalidateQueries({ queryKey: [key] });
    setNotice(message ?? null);
  }

  // Only what is still going (or failed, and needs a look): finished and cancelled work is not "working on".
  const going = (runs.data ?? []).filter((r) => r.status !== "done" && r.status !== "cancelled").slice(0, 3);
  // The order on a phone is the order here; from 1024px home.css puts them in two columns.
  return (
    <div className="home">
      <DailyBrief
        date={dateLabel(timezone)}
        prime={prime}
        bell={(history?.length ?? 0) > 0}
        onLog={onLog}
      />
      {tripOn && <TripMode detail={tripOn} timezone={timezone} />}
      <ForToday rows={rows} feed={feed} onSettled={settled} />
      {going.length > 0 && (
        <Section id="working-on" title="Working on">
          <RowList>
            {going.map((run) => (
              <RunItem key={run.id} run={run} onCancel={(r) => void cancel(r)} />
            ))}
          </RowList>
        </Section>
      )}
      <GetStarted me={me} onLog={onLog} />
      <div className="home-glance">
        <MonthSummary hl={hl} ribbon={dayRibbon(flow)} query={summaryQuery} />
        <MoneyGlance
          spent={spent}
          spentInHeadline={hl?.kind === "spent"}
          query={summaryQuery}
          // Without the budget or last month's figure there is nothing to compare with: not "set a budget".
          partial={budgetsQuery.isError || spendingQuery.isError}
          overall={overall}
          pace={pace({ overall, lastMonthToDate: spending?.last_month_to_date, timezone })}
        />
        <PortfolioGlance portfolio={portfolio} query={portfolioQuery} />
        {!tripOn && <TripGlance detail={trip.isLoading ? undefined : (detail ?? null)} query={trip} />}
      </div>
      {notice && <Toast message={notice} onClose={() => setNotice(null)} />}
    </div>
  );
}
