import type { PlanPay } from "../../spaces/types";

/**
 * What was paid towards a planned cost, in its sheet: the payments (day and amount), what is paid and what is
 * still to pay, and the "Fully paid" switch that makes the plan count for what was paid. Every figure and word is
 * the server's (`PlanPay`); nothing is added up here.
 */
export function CostPayments({
  pay,
  settled,
  onSettled,
}: {
  /** The plan's payments as the server worded them; undefined for a plan nobody has paid towards. */
  pay: PlanPay | undefined;
  settled: boolean;
  onSettled: (settled: boolean) => void;
}) {
  if (!pay) return null;
  return (
    <section className="space-pays" aria-label="Payments">
      <h3 className="field-legend">Payments</h3>
      {pay.words && <p className="space-pays-words">{pay.words}</p>}
      <ul className="space-pays-list">
        {pay.payments.map((p) => (
          <li key={p.itemId}>
            <span className="space-pays-what">
              <span className="space-pays-label" dir="auto">
                {p.label}
              </span>
              {p.dateText && <span className="caption">{p.dateText}</span>}
            </span>
            <span className="space-pays-amount">{p.amount.text}</span>
          </li>
        ))}
      </ul>
      {pay.unavailable.length > 0 && (
        <p className="caption" dir="auto">
          Not counted: {pay.unavailable.map((u) => `${u.label}, ${u.reason}`).join("; ")}
        </p>
      )}
      <label className="check">
        <input type="checkbox" role="switch" checked={settled} onChange={(e) => onSettled(e.target.checked)} />
        Fully paid
      </label>
      <p className="caption space-hint">
        {settled ? `Counts what was paid, ${pay.paid.text}, not the ${pay.planned.text} planned.` : `Counts the ${pay.planned.text} planned until more is paid.`}
      </p>
    </section>
  );
}
