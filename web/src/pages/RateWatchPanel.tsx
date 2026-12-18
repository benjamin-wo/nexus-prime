import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type RateWatch, type Trip, type TripDetail } from "../api";
import { Button } from "../components/ui";
import { formatDate, formatMoney } from "../format";

const editable = (amount?: string) => amount?.replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "") ?? "";

export function RateWatchPanel({ trip, home, watch, onChange }: {
  trip: Trip;
  home: string;
  watch: RateWatch | null;
  onChange: () => void;
}) {
  const client = useQueryClient();
  const [amount, setAmount] = useState(editable(watch?.amount.amount));
  const [ceiling, setCeiling] = useState(editable(watch?.ceiling.amount));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const { id, currency } = trip;

  async function save(stop: boolean) {
    if (busy) return;
    if (!stop && ![amount, ceiling].every((v) => /^\d{1,15}(?:\.\d{1,4})?$/.test(v.trim()) && Number(v) > 0)) {
      setNotice("");
      setError("Enter positive amounts without commas or currency symbols. Use a dot for decimals.");
      return;
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const path = `/travel/trips/${id}/rate-watch`;
      const saved = stop
        ? await api<null>(path, { method: "DELETE" })
        : await api<RateWatch>(path, { method: "PUT", body: { amount: amount.trim(), ceiling: ceiling.trim(), currency, home } });
      client.setQueryData<TripDetail>(["trip", id], (old) => old && { ...old, rate_watch: saved ?? null });
      if (stop) {
        setAmount("");
        setCeiling("");
      }
      setNotice(stop ? "Watch stopped." : "Watch saved.");
      void client.invalidateQueries({ queryKey: ["home"] });
      void client.invalidateQueries({ queryKey: ["next-trip"] });
      onChange();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't update this watch. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="money-form">
      {watch && (watch.cost && watch.published && watch.checked ? (
        <>
          <p><strong>{watch.met ? "Target met" : "Above your limit"}</strong> · {formatMoney(watch.amount)} ≈ {formatMoney(watch.cost)} before fees</p>
          <p className="caption">
            Limit {formatMoney(watch.ceiling)} · <a href="https://frankfurter.dev/" target="_blank" rel="noopener noreferrer">Frankfurter</a> reference rate from {formatDate(watch.published, "UTC")}.
            {" "}Checked {new Date(watch.checked).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}.
          </p>
        </>
      ) : <p>No recent rate available for {currency} to {home}. Your watch is saved.</p>)}
      <p className="money-note">
        Nexus will show a match on Today if the estimate is within your limit. This watch runs through {formatDate(trip.end, "UTC")}. Only you see this. No currency is bought.
      </p>
      <form className="budget-add planned-form" aria-label="Exchange rate watch" onSubmit={(e) => { e.preventDefault(); void save(false); }}>
        <label className="field">
          Amount needed ({currency})
          <input className="input" inputMode="decimal" disabled={busy} required value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="0" />
        </label>
        <label className="field">
          Spend at most ({home})
          <input className="input" inputMode="decimal" disabled={busy} required value={ceiling} onChange={(e) => setCeiling(e.target.value)} placeholder="0" />
        </label>
        <Button type="submit" variant="primary" disabled={busy || !amount.trim() || !ceiling.trim()}>
          {watch ? "Update watch" : "Watch rate"}
        </Button>
        {watch && <Button type="button" disabled={busy} onClick={() => void save(true)}>Stop watching</Button>}
      </form>
      {notice && <p role="status">{notice}</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
    </div>
  );
}
