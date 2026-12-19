import { useQueryClient } from "@tanstack/react-query";

import type { Me } from "../api";
import { LoadError } from "../components/LoadError";
import { MonthPicker } from "../components/MonthPicker";
import { PastBudgets, usePastBudgets } from "../components/PastBudgets";
import { Section } from "../components/ui";
import { monthLabel } from "../months";
import { useMonthParam } from "../useMonthParam";
import { BillsSection } from "./Bills";
import { BudgetsSection, NextMonthBudgets } from "./Budgets";
import { PaydaySection } from "./Payday";
import { SubscriptionsSection } from "./Subscriptions";

/** How many months ahead the picker goes, to give a coming month its own limit. */
const MONTHS_AHEAD = 12;

/** Budgets, scheduled payments, payday and subscriptions. Settings has the rest. A past
 * month shows only how each budget did that month; a coming month shows its limits, each
 * of which can be given a limit of its own; usual limits are changed on this month. */
export function BudgetsPage({ me }: { me: Me }) {
  const client = useQueryClient();
  const { month, current, past, future, setMonth } = useMonthParam(me.user.timezone, MONTHS_AHEAD);
  const budgets = usePastBudgets(month, past || future);
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Budgets</h1>
          <p className="muted">
            {past
              ? `How each budget did in ${monthLabel(month)}.`
              : future
                ? `Limits for ${monthLabel(month)}. A month can have a limit of its own.`
                : "Budgets reset on the 1st; nothing rolls over."}
          </p>
        </div>
        <MonthPicker month={month} current={current} onChange={setMonth} ahead={MONTHS_AHEAD} />
      </div>
      {future ? (
        <Section id="next-budgets" title="Monthly limits">
          {budgets.isLoading && <p className="state">Loading…</p>}
          {budgets.isError && <LoadError message="Couldn't load that month's budgets." query={budgets} />}
          {budgets.data && (
            <NextMonthBudgets
              budgets={budgets.data}
              month={month}
              onChanged={() => void client.invalidateQueries({ queryKey: ["budgets"] })}
            />
          )}
        </Section>
      ) : past ? (
        <Section id="past-budgets" title="Monthly limits" action={<span className="caption">Against today's limits</span>}>
          {budgets.isLoading && <p className="state">Loading…</p>}
          {budgets.isError && <LoadError message="Couldn't load that month's budgets." query={budgets} />}
          {budgets.data && (
            <PastBudgets budgets={budgets.data} month={month} timezone={me.user.timezone} />
          )}
        </Section>
      ) : (
        <div className="plan-grid">
          <BudgetsSection me={me} />
          <BillsSection me={me} />
          <PaydaySection me={me} />
          <SubscriptionsSection />
        </div>
      )}
    </>
  );
}
