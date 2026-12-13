import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, type Memory } from "../api";
import { LoadError } from "../components/LoadError";
import { Button, Section } from "../components/ui";
import { groupMemories, noteHref, noteKey, parseNoteParam } from "./memory/group";
import { MemoryList } from "./memory/MemoryList";
import { MemoryNote } from "./memory/MemoryNote";

import "./settings.css";

/** What Nexus has picked up from your own messages, organised as quiet read-only notes. */
export function MemorySection({ onPrefillChat }: { onPrefillChat?: (text: string) => void } = {}) {
  const client = useQueryClient();
  const [searchParams] = useSearchParams();
  const memories = useQuery({ queryKey: ["memories"], queryFn: () => api<Memory[]>("/memories") });
  const [query, setQuery] = useState("");
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});
  const [openMonths, setOpenMonths] = useState<Record<string, boolean>>({});
  const [confirmAll, setConfirmAll] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const lastOpenedHref = useRef<string | null>(null);

  const items = memories.data ?? [];
  const grouped = useMemo(() => groupMemories(items), [items]);

  const parsedNote = parseNoteParam(searchParams.get("note"));
  const activeNote = parsedNote ? (grouped.notesByKey.get(noteKey(parsedNote.kind, parsedNote.name)) ?? null) : null;

  // Return focus to the note's row when navigating back from a note to the list.
  useEffect(() => {
    if (activeNote) {
      lastOpenedHref.current = noteHref(activeNote.kind, activeNote.name);
      return;
    }
    const targetHref = lastOpenedHref.current;
    if (!targetHref) return;
    lastOpenedHref.current = null;
    const container = containerRef.current;
    if (!container) return;
    const rowLink = [...container.querySelectorAll<HTMLAnchorElement>("a[href]")].find(
      (link) => link.getAttribute("href") === targetHref,
    );
    rowLink?.focus({ preventScroll: true });
  }, [activeNote]);

  async function forgetAll() {
    setError(null);
    try {
      await api("/memories", { method: "DELETE" });
      await client.invalidateQueries({ queryKey: ["memories"] });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't forget everything");
    } finally {
      setConfirmAll(false);
    }
  }

  function toggleGroup(key: string) {
    setExpandedGroups((prev) => ({ ...prev, [key]: !prev[key] }));
  }

  function toggleMonth(month: string, defaultOpen: boolean) {
    setOpenMonths((prev) => ({ ...prev, [month]: !(prev[month] ?? defaultOpen) }));
  }

  return (
    <Section id="memory" title="What Nexus remembers">
      <div ref={containerRef}>
        {!activeNote && (
          <p className="caption set-intro">
            Only from what you tell it. To change or forget one thing, tell Nexus in chat.
          </p>
        )}
        {memories.isLoading && <p className="state">Loading…</p>}
        {memories.isError && <LoadError message="Couldn't load what Nexus remembers." query={memories} />}
        {memories.data?.length === 0 && (
          <p className="state">
            Nothing yet. Tell Nexus things like "Ann is my sister" or "we split dinners 50/50" and it will keep them in mind.
          </p>
        )}
        {items.length > 0 && activeNote && <MemoryNote note={activeNote} onPrefillChat={onPrefillChat} />}
        {items.length > 0 && !activeNote && (
          <>
            <MemoryList
              items={items}
              grouped={grouped}
              query={query}
              onQueryChange={setQuery}
              expandedGroups={expandedGroups}
              onToggleGroup={toggleGroup}
              openMonths={openMonths}
              onToggleMonth={toggleMonth}
              onPrefillChat={onPrefillChat}
            />
            {error && (
              <p className="error-text" role="alert">
                {error}
              </p>
            )}
            <div className="mem-foot">
              {confirmAll ? (
                <span className="quick">
                  <span>Forget everything?</span>
                  <Button variant="danger" onClick={() => void forgetAll()}>
                    Forget all
                  </Button>
                  <Button onClick={() => setConfirmAll(false)}>Keep</Button>
                </span>
              ) : (
                <Button variant="text" onClick={() => setConfirmAll(true)}>
                  Forget everything
                </Button>
              )}
            </div>
          </>
        )}
      </div>
    </Section>
  );
}
