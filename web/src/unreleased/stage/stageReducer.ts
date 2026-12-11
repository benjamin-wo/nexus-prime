import type { ServerMessage, StageScreen, StageSummary, VoiceState } from "./types";

export const MAX_TRANSCRIPT = 6;
export const MAX_CRUMBS = 4;
export const MAX_CACHE = 8;

export interface TranscriptLine {
  role: "user" | "agent";
  text: string;
  final?: boolean;
}

export type StageOverlay = Extract<ServerMessage, { type: "stage.overlay" }>;
export type ScreenTransition = "push" | "recall" | null;

export interface StageState {
  active: StageScreen | null;
  recent: StageSummary[];
  targeted: ReadonlySet<string>;
  targetedScreenId: string | null;
  changed: ReadonlySet<string>;
  voice: { state: VoiceState; pill: string | null };
  audioPlaying: boolean;
  transcript: TranscriptLine[];
  overlay: StageOverlay | null;
  navEcho: string | null;
  undo: boolean;
  crumbs: string[];
  cache: ReadonlyMap<string, StageScreen>;
  connected: boolean;
  stackOpen: boolean;
  transition: ScreenTransition;
  error: string | null;
}

export type StageAction =
  | ServerMessage
  | { type: "ws.open" }
  | { type: "ws.close" }
  | { type: "clear.targeted" }
  | { type: "clear.changed" }
  | { type: "clear.navEcho" }
  | { type: "clear.undo" }
  | { type: "clear.error" }
  | { type: "stack.set"; open: boolean }
  | { type: "voice.audio.start" }
  | { type: "voice.audio.drain" }
  | { type: "voice.audio.stop" };

export function createInitialStageState(): StageState {
  return {
    active: null,
    recent: [],
    targeted: new Set<string>(),
    targetedScreenId: null,
    changed: new Set<string>(),
    voice: { state: "idle", pill: null },
    audioPlaying: false,
    transcript: [],
    overlay: null,
    navEcho: null,
    undo: false,
    crumbs: [],
    cache: new Map<string, StageScreen>(),
    connected: false,
    stackOpen: false,
    transition: null,
    error: null,
  };
}

export function screenToSummary(screen: StageScreen): StageSummary {
  return {
    screen_id: screen.screen_id,
    template: screen.template,
    title: screen.title,
    crumb: screen.crumb,
    pinned: screen.pinned,
    created_at: screen.created_at,
  };
}

function putCache(cache: ReadonlyMap<string, StageScreen>, screen: StageScreen): Map<string, StageScreen> {
  const next = new Map(cache);
  next.delete(screen.screen_id);
  next.set(screen.screen_id, screen);
  while (next.size > MAX_CACHE) {
    const oldest = next.keys().next().value;
    if (oldest === undefined) break;
    next.delete(oldest);
  }
  return next;
}

function appendCrumb(crumbs: readonly string[], crumb: string): string[] {
  const trimmed = crumb.trim();
  if (!trimmed) return [...crumbs];
  if (crumbs[crumbs.length - 1] === trimmed) return [...crumbs];
  return [...crumbs, trimmed].slice(-MAX_CRUMBS);
}

function prependRecent(
  recent: readonly StageSummary[],
  summary: StageSummary | null,
  excludeId?: string,
): StageSummary[] {
  const filtered = recent.filter(
    (item) => item.screen_id !== excludeId && (!summary || item.screen_id !== summary.screen_id),
  );
  return summary ? [summary, ...filtered] : filtered;
}

function appendTranscript(
  lines: readonly TranscriptLine[],
  next: { role: "user" | "agent"; text: string; final: boolean },
): TranscriptLine[] {
  const last = lines[lines.length - 1];
  if (last && last.final === false && last.role === next.role) {
    return [...lines.slice(0, -1), { role: next.role, text: next.text, final: next.final }];
  }
  return [...lines, { role: next.role, text: next.text, final: next.final }].slice(-MAX_TRANSCRIPT);
}

export function stageReducer(state: StageState, action: StageAction): StageState {
  switch (action.type) {
    case "ws.open":
      return { ...state, connected: true, error: null };

    case "ws.close":
      return { ...state, connected: false };

    case "clear.targeted":
      return state.targeted.size === 0 && state.targetedScreenId === null
        ? state
        : { ...state, targeted: new Set<string>(), targetedScreenId: null };

    case "clear.changed":
      return state.changed.size === 0 ? state : { ...state, changed: new Set<string>() };

    case "clear.navEcho":
      return state.navEcho === null ? state : { ...state, navEcho: null };

    case "clear.undo":
      return !state.undo ? state : { ...state, undo: false };

    case "clear.error":
      return state.error === null ? state : { ...state, error: null };

    case "stack.set":
      return state.stackOpen === action.open ? state : { ...state, stackOpen: action.open };

    case "stage.sync": {
      const cache = action.active ? putCache(state.cache, action.active) : state.cache;
      const crumbs = action.active ? appendCrumb([], action.active.crumb) : [];
      return {
        ...state,
        active: action.active,
        recent: action.recent,
        targeted: new Set<string>(),
        targetedScreenId: null,
        changed: new Set<string>(),
        overlay: null,
        undo: false,
        crumbs,
        cache,
        transition: null,
        error: null,
      };
    }

    case "stage.push": {
      const incoming = action.screen;
      const prev = state.active && state.active.screen_id !== incoming.screen_id ? state.active : null;
      let cache = state.cache;
      if (prev) cache = putCache(cache, prev);
      cache = putCache(cache, incoming);
      const recent = prependRecent(state.recent, prev ? screenToSummary(prev) : null, incoming.screen_id);
      const clearTarget =
        state.targetedScreenId === null ||
        state.targetedScreenId === incoming.screen_id ||
        state.targetedScreenId === state.active?.screen_id;
      return {
        ...state,
        active: incoming,
        recent,
        targeted: clearTarget ? new Set<string>() : state.targeted,
        targetedScreenId: clearTarget ? null : state.targetedScreenId,
        changed: new Set<string>(),
        undo: false,
        crumbs: appendCrumb(state.crumbs, incoming.crumb),
        cache,
        transition: prev ? "push" : state.transition,
        error: null,
      };
    }

    case "stage.patch": {
      const patched = action.screen;
      const cache = putCache(state.cache, patched);
      const isCurrent = state.active?.screen_id === patched.screen_id;
      const active = isCurrent || state.active === null ? patched : state.active;
      const recent = state.recent.map((item) =>
        item.screen_id === patched.screen_id ? screenToSummary(patched) : item,
      );
      const clearTarget = state.targetedScreenId === patched.screen_id;
      const crumbs =
        isCurrent && state.crumbs.length > 0 && patched.crumb.trim()
          ? [...state.crumbs.slice(0, -1), patched.crumb.trim()]
          : state.crumbs;
      return {
        ...state,
        active,
        recent,
        targeted: clearTarget ? new Set<string>() : state.targeted,
        targetedScreenId: clearTarget ? null : state.targetedScreenId,
        changed: new Set<string>(action.changed_refs),
        undo: action.undoable,
        crumbs,
        cache,
        error: null,
      };
    }

    case "stage.dismiss": {
      const cache = new Map(state.cache);
      cache.delete(action.screen_id);
      const recent = state.recent.filter((item) => item.screen_id !== action.screen_id);
      const dismissedActive = state.active?.screen_id === action.screen_id;
      return {
        ...state,
        active: dismissedActive ? null : state.active,
        recent,
        targeted: dismissedActive || state.targetedScreenId === action.screen_id ? new Set<string>() : state.targeted,
        targetedScreenId:
          dismissedActive || state.targetedScreenId === action.screen_id ? null : state.targetedScreenId,
        changed: dismissedActive ? new Set<string>() : state.changed,
        undo: dismissedActive ? false : state.undo,
        cache,
      };
    }

    case "stage.target":
      return {
        ...state,
        targeted: new Set<string>(action.anchors),
        targetedScreenId: action.screen_id,
        voice:
          action.status_pill !== null
            ? { state: state.voice.state, pill: action.status_pill }
            : state.voice,
      };

    case "stage.nav": {
      const navEcho = action.echo && action.echo.trim() ? action.echo : state.navEcho;
      if (action.action === "open_stack") {
        return { ...state, stackOpen: true, navEcho };
      }
      if (action.action === "recall" && action.target_id) {
        const cached = state.cache.get(action.target_id);
        if (cached) {
          const prev = state.active && state.active.screen_id !== cached.screen_id ? state.active : null;
          let cache = state.cache;
          if (prev) cache = putCache(cache, prev);
          cache = putCache(cache, cached);
          const recent = prependRecent(state.recent, prev ? screenToSummary(prev) : null, cached.screen_id);
          return {
            ...state,
            active: cached,
            recent,
            targeted: new Set<string>(),
            targetedScreenId: null,
            changed: new Set<string>(),
            crumbs: appendCrumb(state.crumbs, cached.crumb),
            cache,
            navEcho,
            stackOpen: false,
            transition: "recall",
          };
        }
      }
      if (
        action.action === "switch_tab" &&
        action.target_id &&
        state.active &&
        state.active.screen_id === action.screen_id &&
        state.active.template === "itinerary_timeline"
      ) {
        const timeline = state.active as StageScreen<"itinerary_timeline">;
        if (timeline.payload.days.some((d) => d.key === action.target_id)) {
          const updated: StageScreen<"itinerary_timeline"> = {
            ...timeline,
            payload: { ...timeline.payload, active_day: action.target_id },
          };
          return {
            ...state,
            active: updated,
            cache: putCache(state.cache, updated),
            navEcho,
          };
        }
      }
      return { ...state, navEcho };
    }

    case "stage.overlay":
      return {
        ...state,
        overlay: action.open ? action : null,
      };

    case "voice.status": {
      if (action.state === "idle" && state.audioPlaying) {
        return {
          ...state,
          voice: { state: "speaking", pill: action.pill },
        };
      }
      const overridesPlayback =
        action.state === "listening" || action.state === "transcribing" || action.state === "thinking";
      return {
        ...state,
        voice: { state: action.state, pill: action.pill },
        audioPlaying: overridesPlayback ? false : state.audioPlaying,
      };
    }

    case "voice.audio.start":
      return {
        ...state,
        audioPlaying: true,
        voice: state.voice.state === "speaking" ? state.voice : { ...state.voice, state: "speaking" },
      };

    case "voice.audio.drain":
      if (!state.audioPlaying) return state;
      return {
        ...state,
        audioPlaying: false,
        voice: state.voice.state === "speaking" ? { ...state.voice, state: "idle" } : state.voice,
      };

    case "voice.audio.stop":
      if (!state.audioPlaying && state.voice.state !== "speaking") return state;
      return {
        ...state,
        audioPlaying: false,
        voice: state.voice.state === "speaking" ? { ...state.voice, state: "idle" } : state.voice,
      };

    case "voice.transcript":
      return {
        ...state,
        transcript: appendTranscript(state.transcript, {
          role: action.role,
          text: action.text,
          final: action.final,
        }),
      };

    case "voice.audio":
    case "ping":
      return state;

    case "error":
      return { ...state, error: action.message };
  }
}
