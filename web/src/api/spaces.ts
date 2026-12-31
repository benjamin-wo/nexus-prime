import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";

import type { ItemKind, Look, PersonStatus, PlanPay, RenderedBlock } from "../spaces/types";
import { api, ApiError } from "./core";

/**
 * Spaces (ADR 0009, plan step 3.4): the shapes the server sends, one hook for each read and one function for each
 * change. The server's contract is the one in the plan for step 3.3; JSON is snake_case except inside `blocks`,
 * which is exactly `RenderedBlock[]` from `spaces/types.ts`.
 *
 * Every change carries a client `op_id`, a UUID made once per change by the caller (`newOpId`) and sent again,
 * unchanged, when the same change is retried, so a retry after a lost answer changes things once.
 *
 * Only types come from `spaces/types.ts`, so this file adds nothing of the blocks to the main bundle.
 */

export type SpaceStatus = "active" | "archived";

export type SpaceSummary = {
  id: string;
  title: string;
  look: Look;
  goal_date: string | null;
  goal_text: string | null;
  status: SpaceStatus;
  updated_at: string;
};

export type SpaceMoney = { amount: string; currency: string };

export type UnitKind = "count" | "distance_time" | "amount" | "number";

/** An item's data as the server stores it (the domain model as JSON: money and numbers as text, dates as ISO). */
export type ItemJson =
  | {
      kind: "measure";
      label: string;
      unit: UnitKind;
      better: "lower" | "higher" | null;
      /** Seconds for a time, else the count, amount or number. */
      target: string | null;
      distance_m: number | null;
      currency: string | null;
      adds_up: boolean | null;
      unit_label: string | null;
      /** Numbers-free: its target is a body figure, so the server sent `target: null` and this. */
      hidden?: boolean;
    }
  | {
      kind: "result";
      measure_id: string;
      /** Null when `hidden` (numbers-free): the figure is not sent. */
      value: string | null;
      on: string;
      hidden?: boolean;
    }
  | { kind: "task"; title: string; due: string | null; done: boolean }
  | { kind: "person"; name: string; status: PersonStatus; note: string | null }
  | {
      kind: "cost";
      label: string;
      amount: string | null;
      currency: string | null;
      linked: boolean;
      transaction_id: string | null;
      /** A payment: the id of the planned cost it pays towards (a payment is a linked cost). */
      pays: string | null;
      /** A planned cost paid in full, whatever was planned. */
      settled: boolean;
    }
  | { kind: "note"; text: string };

export type SpaceItemJson = { id: string; kind: ItemKind; data: ItemJson };

/** How a space has ended, worked out on the server: every target reached ("Target reached, 5 days early"), or the date passed
 * (a neutral line, a recap of what the space holds and, until a note is written after the date, the question). */
export type SpaceFinish = {
  state: "reached" | "passed";
  title: string;
  recap: string | null;
  /** "How did it go?" is still to be asked. */
  ask: boolean;
  /** Reached: the measure a new target is set on. */
  measure_id: string | null;
};

export type SpaceDetail = SpaceSummary & {
  version: number;
  /** Today in the person's own zone, as an ISO day. */
  today: string;
  budget: SpaceMoney | null;
  tracks_body: boolean;
  blocks: RenderedBlock[];
  /** Each planned cost that has payments, by its item id: what is paid and to pay, and the payments. */
  plans: Record<string, PlanPay>;
  /** "Will I make it?" as one finished sentence, or null: there is not enough to say yet. */
  pace: string | null;
  finish: SpaceFinish | null;
  /** Numbers-free: body figures (weights, measurements, calories, macros) are left out of the blocks and items. */
  numbers_hidden?: boolean;
  items: SpaceItemJson[];
};

export type Undo = { token: string; label: string };
export type SpaceChange = { space: SpaceDetail; undo: Undo | null; /** The ids of the items it touched. */ changed: string[] };

/** What a new item is sent as: its kind and its fields. */
export type NewItem = { kind: ItemKind } & Record<string, unknown>;

export type SpacePatch = {
  title?: string;
  look?: Look;
  goal_date?: string | null;
  budget?: SpaceMoney | null;
};

export const spaceKey = {
  list: ["spaces"] as const,
  one: (id: string) => ["space", id] as const,
};

/** A fresh id for one change. Keep it for as long as that change may be sent again. */
export function newOpId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  // An older WebView with no randomUUID: a version 4 UUID from random bytes.
  const bytes = new Uint8Array(16);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") crypto.getRandomValues(bytes);
  else for (let i = 0; i < 16; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

/** The list for Library: nothing is asked of the server unless the feature is on for this person. */
export function useSpaces(enabled: boolean) {
  return useQuery({
    queryKey: spaceKey.list,
    queryFn: () => api<{ spaces: SpaceSummary[] }>("/spaces").then((r) => r.spaces),
    enabled,
    staleTime: 30_000,
  });
}

/** One space. A 404 (missing, someone else's, or the feature is off) and a 403 (Health not on) are answers,
 * not blips to retry. */
export function useSpace(id: string) {
  return useQuery({
    queryKey: spaceKey.one(id),
    queryFn: () => api<SpaceDetail>(`/spaces/${encodeURIComponent(id)}`),
    refetchOnWindowFocus: true,
    retry: (failures, error) => !(error instanceof ApiError && (error.status === 404 || error.status === 403)) && failures < 3,
  });
}

/** Puts a changed space into the cache and tells the list. */
export function useSpaceCache() {
  const client = useQueryClient();
  return useMemo(
    () => ({
      put(space: SpaceDetail) {
        // Two quick changes can be answered out of order: an older answer never replaces a newer one.
        client.setQueryData<SpaceDetail>(spaceKey.one(space.id), (was) => (was && was.version > space.version ? was : space));
        void client.invalidateQueries({ queryKey: spaceKey.list });
      },
      forget(id: string) {
        client.removeQueries({ queryKey: spaceKey.one(id) });
        void client.invalidateQueries({ queryKey: spaceKey.list });
      },
      refetch(id: string) {
        return client.invalidateQueries({ queryKey: spaceKey.one(id) });
      },
    }),
    [client],
  );
}

const base = (id: string) => `/spaces/${encodeURIComponent(id)}`;

export const spacesApi = {
  patch: (id: string, opId: string, version: number, changes: SpacePatch) =>
    api<SpaceChange>(base(id), { method: "PATCH", body: { op_id: opId, version, ...changes } }),
  addItem: (id: string, opId: string, item: NewItem) =>
    api<SpaceChange>(`${base(id)}/items`, { method: "POST", body: { op_id: opId, item } }),
  changeItem: (id: string, opId: string, itemId: string, changes: Record<string, unknown>) =>
    api<SpaceChange>(`${base(id)}/items/${encodeURIComponent(itemId)}`, { method: "PATCH", body: { op_id: opId, changes } }),
  removeItem: (id: string, opId: string, itemId: string) =>
    api<SpaceChange>(`${base(id)}/items/${encodeURIComponent(itemId)}?op_id=${encodeURIComponent(opId)}`, { method: "DELETE" }),
  archive: (id: string, opId: string) => api<SpaceChange>(`${base(id)}/archive`, { method: "POST", body: { op_id: opId } }),
  restore: (id: string, opId: string) => api<SpaceChange>(`${base(id)}/restore`, { method: "POST", body: { op_id: opId } }),
  remove: (id: string) => api<{ linked_kept: number }>(base(id), { method: "DELETE" }),
  undo: (token: string) => api<{ space: SpaceDetail | null }>("/spaces/undo", { method: "POST", body: { token } }),
};
