import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api, type DayWatch, type Trip } from "../api";
import { Button, Section } from "../components/ui";
import { day, todayIso } from "./TripBits";

type Props = {
  trip: Trip;
  watch?: DayWatch | null;
  selected: string;
  expanded: boolean;
  onChange: () => Promise<unknown>;
  onPlan: (day: string) => void;
};

export function DayWatchPanel({ trip, watch, selected, expanded, onChange, onPlan }: Props) {
  const client = useQueryClient();
  const panel = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(expanded);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const first = trip.start > todayIso() ? trip.start : todayIso();
  const initial = selected >= first && selected <= trip.end ? selected : first;

  useEffect(() => {
    if (expanded) {
      setOpen(true);
      panel.current?.scrollIntoView?.({ block: "center" });
    }
  }, [expanded]);

  async function save(form?: FormData) {
    if (busy) return;
    setNotice("");
    setError("");
    const value = (key: string) => String(form?.get(key) ?? "").trim() || null;
    const start = value("start");
    const end = value("end");
    if (!!start !== !!end || (start && end && start >= end)) {
      setError("Enter both family times with the end after the start.");
      return;
    }
    setBusy(true);
    try {
      const path = `/travel/trips/${trip.id}/day-watch`;
      await api<null>(path, form
        ? { method: "PUT", body: { day: value("day"), city: value("city"), start, end } }
        : { method: "DELETE" });
      await Promise.all([onChange(), client.invalidateQueries({ queryKey: ["home"] }),
        client.invalidateQueries({ queryKey: ["next-trip"] })]);
      setNotice(form ? "Day watch saved." : "Day watch stopped.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn’t update your day watch.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section
      id="prep-watch"
      title={<span ref={panel}>Watch a travel day</span>}
      className="prep-card"
      action={
        <Button variant="text" size="sm" aria-expanded={open} aria-controls="day-watch-fields"
          onClick={() => setOpen(!open)}>
          {open ? "Hide" : watch ? "Review" : "Set up"}
        </Button>
      }
    >
      <p className="caption">
        {watch ? `Watching ${day(watch.day)}` : "Check for tight connections, family conflicts and bad weather."}
      </p>
      <div id="day-watch-fields" hidden={!open}>
        {watch && (
          <div className="day-evidence">
            {watch.message && <strong>{watch.message}</strong>}
            {watch.start && <span>Family time · {watch.start} to {watch.end}</span>}
            {watch.city && (watch.checked ? (
              <span className="caption">
                {watch.place} · {watch.condition ?? "Daily forecast"}{watch.rain !== null && ` · ${watch.rain}% rain`}
                {" · "}<a href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer">Open-Meteo</a>
                {" "}checked {new Date(watch.checked).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
              </span>
            ) : <span className="caption">No current forecast for this day. Weather checks cover today and the next two days.</span>)}
            <Button type="button" onClick={() => onPlan(watch.day)}>Review {day(watch.day)} on Plan</Button>
          </div>
        )}
        <p className="money-note">Today flags issues up to two days ahead. Check delays with your carrier.</p>
        <form className="day-watch-form" aria-label="Watch a trip day" key={JSON.stringify([watch?.day, watch?.city, watch?.start, watch?.end])}
          onSubmit={(event) => { event.preventDefault(); void save(new FormData(event.currentTarget)); }}>
          <label className="field">Trip day
            <input className="input" type="date" name="day" required min={first} max={trip.end} defaultValue={watch?.day ?? initial} />
          </label>
          <label className="field">Weather city (optional)
            <input className="input" name="city" placeholder="Kyoto" minLength={2} maxLength={60} defaultValue={watch?.city ?? ""} />
          </label>
          <p className="caption">Only you see this watch. Entering a city sends it to Open-Meteo for the forecast. Family times stay private.</p>
          <fieldset>
            <legend>Family time (optional) · local time</legend>
            <label className="field">From<input type="time" className="input" name="start" defaultValue={watch?.start ?? ""} /></label>
            <label className="field">Until<input type="time" className="input" name="end" defaultValue={watch?.end ?? ""} /></label>
          </fieldset>
          <Button type="submit" variant="primary" disabled={busy}>{watch ? "Update day watch" : "Watch this day"}</Button>
          {watch && <Button type="button" disabled={busy} onClick={() => void save()}>Stop day watch</Button>}
        </form>
      </div>
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert" className="error-text">{error}</p>}
    </Section>
  );
}
