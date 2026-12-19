import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { useEffect, useState } from "react";

/**
 * The query cache lives in memory, so every cold start of the page (Telegram reopening the Mini App, the OS
 * discarding a WebView that was in the background) began with every screen blank and loading. The last answers
 * for the screens people return to are kept in localStorage and put back before the first render; they are
 * stale by their original time, so each is refetched at once, and the screen shows them meanwhile.
 *
 * Kept per person (a different user, an old copy or a changed shape is ignored) and cleared on sign-out.
 */
const STORAGE_KEY = "nexus-query-cache";
const VERSION = 1;
/** A copy older than this is not worth showing. */
export const MAX_AGE_MS = 6 * 60 * 60_000;
/** A copy this large is not kept: storage is small in a WebView. */
const MAX_BYTES = 1_000_000;
const SAVE_DELAY_MS = 1000;

/** Reads of money and travel, and the chat's history; nothing that is a form or a one-time answer. */
const KEEP = new Set(["summary", "spending-months", "budgets", "wallets", "ious", "trips", "trip"]);

export function isKept(key: QueryKey): boolean {
  const [first, second] = key;
  return typeof first === "string" && (KEEP.has(first) || (first === "transactions" && second === "latest"));
}

type Saved = { v: number; user: number; savedAt: number; queries: { key: QueryKey; data: unknown; at: number }[] };

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

/** Puts the saved answers into the cache (never over one it already has). Returns how many. */
export function restoreQueries(client: QueryClient, user: number, now = Date.now()): number {
  const store = storage();
  let saved: Saved;
  try {
    saved = JSON.parse(store?.getItem(STORAGE_KEY) ?? "null");
  } catch {
    return 0;
  }
  if (!saved || saved.v !== VERSION || saved.user !== user || now - saved.savedAt > MAX_AGE_MS || !Array.isArray(saved.queries)) return 0;
  let count = 0;
  for (const { key, data, at } of saved.queries) {
    if (!Array.isArray(key) || !isKept(key) || data === undefined || client.getQueryData(key) !== undefined) continue;
    client.setQueryData(key, data, { updatedAt: at });
    // Always stale, however recent: the last save can miss a change made just before the page closed, so
    // what's restored only stands in until the first fetch.
    void client.invalidateQueries({ queryKey: key, exact: true, refetchType: "none" });
    count += 1;
  }
  return count;
}

export function clearPersisted(): void {
  try {
    storage()?.removeItem(STORAGE_KEY);
  } catch {
    // Nothing to clear if storage is closed.
  }
}

function save(client: QueryClient, user: number): void {
  const queries = client
    .getQueryCache()
    .getAll()
    .filter((q) => q.state.status === "success" && q.state.data !== undefined && isKept(q.queryKey))
    .map((q) => ({ key: q.queryKey, data: q.state.data, at: q.state.dataUpdatedAt }));
  const text = JSON.stringify({ v: VERSION, user, savedAt: Date.now(), queries } satisfies Saved);
  try {
    if (text.length > MAX_BYTES) storage()?.removeItem(STORAGE_KEY);
    else storage()?.setItem(STORAGE_KEY, text);
  } catch {
    // Storage full or closed: the app works the same, it just opens cold.
  }
}

/** Saves the kept answers a moment after each change, and once more when stopped. */
export function startPersisting(client: QueryClient, user: number): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const unsubscribe = client.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" && event.type !== "removed") return;
    if (!isKept(event.query.queryKey)) return;
    clearTimeout(timer);
    timer = setTimeout(() => {
      timer = undefined;
      save(client, user);
    }, SAVE_DELAY_MS);
  });
  // Save at once when the page is hidden or closed, so a reload or Telegram closing the app doesn't lose the
  // last change to the save's delay.
  const flush = () => {
    if (timer === undefined) return;
    clearTimeout(timer);
    timer = undefined;
    save(client, user);
  };
  const onHide = () => {
    if (document.visibilityState === "hidden") flush();
  };
  window.addEventListener("pagehide", flush);
  document.addEventListener("visibilitychange", onHide);
  return () => {
    window.removeEventListener("pagehide", flush);
    document.removeEventListener("visibilitychange", onHide);
    unsubscribe();
    if (timer !== undefined) {
      clearTimeout(timer);
      save(client, user);
    }
  };
}

/** Restore before the first render of the signed-in app, then keep saving. */
export function usePersistedQueries(client: QueryClient, user: number): void {
  useState(() => restoreQueries(client, user));
  useEffect(() => startPersisting(client, user), [client, user]);
}
