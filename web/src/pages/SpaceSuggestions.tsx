import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../api";
import { Button, Section } from "../components/ui";

import "./settings.css";

/** What Settings knows about suggestions for a user with spaces: the switch, and how many things they
 * said "Don't suggest this" or "Not now" to (never what they said). ``shown``: false while the server only records
 * what it would suggest, and then the row is left out. */
export type SpaceSuggestions = { enabled: boolean; blocked: number; shown: boolean };

export const SUGGESTIONS_KEY = ["space-suggestions"];
const PATH = "/spaces/suggestions";

/** Prime may offer to file what you say in one of your spaces, ask a quick question when it is not clear, or offer a new one. This is where
 * to turn that off, and where to forget what you said no to. */
export function SpaceSuggestionsSection() {
  const client = useQueryClient();
  const found = useQuery({ queryKey: SUGGESTIONS_KEY, queryFn: () => api<SpaceSuggestions>(PATH) });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  async function run(method: "PATCH" | "DELETE", body: unknown, done: string) {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      client.setQueryData(SUGGESTIONS_KEY, await api<SpaceSuggestions>(PATH, { method, body }));
      setNote(done);
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : "Couldn't save");
    } finally {
      setBusy(false);
    }
  }

  const data = found.data;
  return (
    <Section id="space-suggestions" title="Space suggestions">
      <p className="caption set-intro">In chat</p>
      {found.isLoading && <p className="state">Loading…</p>}
      {found.isError && <p className="state error-text">Couldn't load your space suggestions.</p>}
      {data && (
        <>
          <label className="share-switch">
            <input
              type="checkbox"
              role="switch"
              checked={data.enabled}
              disabled={busy}
              onChange={(e) => void run("PATCH", { enabled: e.target.checked }, e.target.checked ? "Suggestions are on." : "Suggestions are off.")}
              aria-describedby="space-suggestions-hint"
            />
            <span>Suggest spaces in chat</span>
          </label>
          <p id="space-suggestions-hint" className="caption">
            When you tell me something a space of yours tracks, I may add it, with an Undo, or ask a quick question when I am not sure it belongs there or which of two spaces it is for. When you
            say you want to work on something no space holds, I may offer to make one. At most two a day, never from a photo or a
            forwarded message, and off means I don&apos;t even look.
          </p>
          <div className="actions">
            <Button size="sm" variant="secondary" disabled={busy || data.blocked === 0} onClick={() => void run("DELETE", undefined, "Forgotten. I may suggest those again.")}>
              Reset what I said no to
            </Button>
          </div>
          <p className="caption">
            {data.blocked === 0
              ? "You haven't said no to anything."
              : `You've said no to ${data.blocked} ${data.blocked === 1 ? "thing" : "things"}.`}
          </p>
        </>
      )}
      {note && (
        <p className="caption" role="status">
          {note}
        </p>
      )}
      {error && (
        <p className="error-text" role="alert">
          {error}
        </p>
      )}
    </Section>
  );
}
