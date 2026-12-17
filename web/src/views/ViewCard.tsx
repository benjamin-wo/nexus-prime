import { useId, useRef } from "react";

import { LoadError } from "../components/LoadError";
import { Button, Section } from "../components/ui";
import { useInView, useViewFigures } from "./hooks";
import {
  BudgetsCard,
  LoggedCard,
  OutlookCard,
  PortfolioCard,
  RecordsCard,
  SpendingCard,
  TodayCard,
  TripBudgetCard,
  TripPlanCard,
  TripsCard,
  WeightCard,
  WorkoutCard,
} from "./kinds";
import { KIND_LABEL, viewPath } from "./paths";
import type * as T from "./types";
import type { CardView } from "./types";

import "./views.css";

/** The card for a kind, from the figures the server sent for it. Null for a kind this app has no card for. */
function Body({ view, summary, open, onChanged }: { view: CardView; summary: unknown; open: () => void; onChanged?: () => void }) {
  const p = { focus: view.focus, open };
  switch (view.kind) {
    case "finance.entry":
      return <LoggedCard figures={summary as T.EntryFigures} onChanged={onChanged} />;
    case "finance.month_outlook":
      return <OutlookCard {...p} figures={summary as T.OutlookFigures} />;
    case "finance.budgets":
      return <BudgetsCard {...p} figures={summary as T.BudgetsFigures} />;
    case "finance.spending":
      return <SpendingCard {...p} figures={summary as T.SpendingFigures} />;
    case "travel.trip_budget":
      return <TripBudgetCard {...p} figures={summary as T.TripFigures} />;
    case "travel.trip_plan":
      return <TripPlanCard {...p} figures={summary as T.TripPlanFigures} />;
    case "travel.trips":
      return <TripsCard open={open} />;
    case "invest.portfolio":
      return <PortfolioCard {...p} figures={summary as T.PortfolioFigures} />;
    case "health.today":
      return <TodayCard {...p} figures={summary as T.TodayFigures} />;
    case "health.weight_trend":
      return <WeightCard {...p} figures={summary as T.WeightFigures} />;
    case "health.workout":
      return <WorkoutCard {...p} figures={summary as T.WorkoutFigures} />;
    case "health.records":
      return <RecordsCard {...p} figures={summary as T.RecordsFigures} />;
    default:
      return null;
  }
}

/** A view in the chat: a compact, read-only card. Its caption comes from the frame (or, for a line from the
 * history, from the figures when they arrive); its figures are fetched fresh, the frame's summary standing in
 * while they load. `onOpen` is given the page's path. A history card (`lazy`) fetches once it is scrolled to. */
export function ViewCard({
  view,
  lazy = false,
  onOpen,
  onChanged,
}: {
  view: CardView;
  lazy?: boolean;
  onOpen: (path: string) => void;
  /** Something a card did changed the user's data (an entry's Undo): the pages behind the chat read it again. */
  onChanged?: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const seen = useInView(ref, !lazy);
  const figures = useViewFigures(view, seen);
  const id = useId();
  const path = viewPath(view.kind, view.params);
  const caption = figures.data?.caption || view.caption || KIND_LABEL[view.kind] || "Details";
  const open = () => {
    if (path) onOpen(path);
  };
  if (view.kind === "finance.entry") {
    // A confirmation, not a page: one soft row with no heading and no Open (it keeps a label for readers).
    return (
      <div ref={ref} className="view-card" data-focus="false" data-kind={view.kind}>
        {figures.isError ? (
          <LoadError message="Couldn't load this entry." query={figures} />
        ) : !figures.data ? (
          <p className="state vc-logged vc-logged-wait" role="status" aria-label={caption} aria-busy={seen}>
            Loading…
          </p>
        ) : (
          <Body view={view} summary={figures.data.summary} open={open} onChanged={onChanged} />
        )}
      </div>
    );
  }
  return (
    <div ref={ref} className="view-card" data-focus={view.focus ? "true" : "false"} data-kind={view.kind}>
      <Section
        id={id}
        title={caption}
        action={
          path ? (
            <Button variant="text" aria-label={`Open ${caption}`} onClick={open}>
              Open
            </Button>
          ) : undefined
        }
      >
        {figures.isError ? (
          <LoadError message="Couldn't load this view." query={figures} />
        ) : !figures.data ? (
          <p className="state" aria-busy={seen}>
            Loading…
          </p>
        ) : (
          <Body view={view} summary={figures.data.summary} open={open} />
        )}
      </Section>
    </div>
  );
}

/** The views under one of Prime's lines, in order. */
export function ViewCards({
  views,
  lazy,
  rise,
  onOpen,
  onChanged,
}: {
  views: CardView[];
  lazy?: boolean;
  /** The cards come with a reply that has just arrived: they rise into place with its line. */
  rise?: boolean;
  onOpen: (path: string) => void;
  onChanged?: () => void;
}) {
  if (views.length === 0) return null;
  return (
    <div className={`msg-views${rise ? " msg-rise msg-rise-view" : ""}`}>
      {views.map((v) => (
        <ViewCard key={v.view_id ?? `${v.kind}:${JSON.stringify(v.params)}`} view={v} lazy={lazy} onOpen={onOpen} onChanged={onChanged} />
      ))}
    </div>
  );
}
