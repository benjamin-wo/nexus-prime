// Wire contract for the unreleased Stage demo. Mirrors src/nexus/unreleased/stage/schemas.py:
// change both together. One WebSocket, /api/unreleased/stage/ws, carries every message.

export type TemplateId =
  | "visual_moodboard"
  | "side_by_side_comparison"
  | "deep_dive_reader"
  | "itinerary_timeline";

export interface VoiceAnchor {
  ref: string; // "#1"
  entity_type: "place" | "area" | "slot" | "section" | "day";
  entity_id: string;
  label: string;
}

export interface MoodboardItem {
  anchor_ref: string;
  title: string;
  subtitle: string;
  image_url: string | null;
  attribution: string;
  place_id: string | null;
  lat: number | null;
  lng: number | null;
}
export interface VisualMoodboardPayload {
  layout: "2x2" | "3x2";
  items: MoodboardItem[];
}

export interface ComparisonColumn {
  anchor_ref: string;
  title: string;
  subtitle: string;
  image_url: string | null;
  badge: string | null;
}
export interface ComparisonMetric {
  label: string;
  values: string[];
  best_index: number | null;
}
export interface SideBySideComparisonPayload {
  columns: ComparisonColumn[];
  metrics: ComparisonMetric[];
}

export interface ReaderSection {
  anchor_ref: string;
  heading: string;
  summary: string;
  body: string;
  default_open: boolean;
}
export interface DeepDiveReaderPayload {
  subtitle: string;
  image_url: string | null;
  source_label: string;
  sections: ReaderSection[];
  pin_label: string | null;
  pinned: boolean;
}

export type SlotKind =
  | "sight"
  | "meal"
  | "cafe"
  | "reset"
  | "walk"
  | "shopping"
  | "stay"
  | "flight"
  | "train";
export interface ItinerarySlot {
  slot_id: string;
  anchor_ref: string;
  start: string; // "09:30"
  duration_min: number;
  title: string;
  kind: SlotKind;
  place_id: string | null;
  lat: number | null;
  lng: number | null;
  opening: string | null; // "08:30-17:00"
  transit_to_next_min: number | null;
  transit_mode: "walk" | "transit" | "drive" | null;
  rain_swap: string | null;
  fixed_start: boolean; // a booking: reflow never moves it
}
export interface ItineraryDay {
  key: string; // "day_1"
  label: string;
  date: string | null;
  slots: ItinerarySlot[];
}
export interface FeasibilityIssue {
  day_key: string;
  slot_id: string;
  kind: "transit_gap" | "closed" | "overlap";
  message: string;
  suggested_start: string | null;
}
export interface ItineraryTimelinePayload {
  city: string;
  days: ItineraryDay[];
  active_day: string;
  issues: FeasibilityIssue[];
  /** The user's trip this screen was opened from; saving always makes a new trip. */
  source_trip?: string | null;
}

export interface PayloadByTemplate {
  visual_moodboard: VisualMoodboardPayload;
  side_by_side_comparison: SideBySideComparisonPayload;
  deep_dive_reader: DeepDiveReaderPayload;
  itinerary_timeline: ItineraryTimelinePayload;
}

export interface StageScreen<T extends TemplateId = TemplateId> {
  screen_id: string;
  template: T;
  kind?: string;
  title: string;
  glasses_chip: string;
  crumb: string;
  anchors: VoiceAnchor[];
  payload: PayloadByTemplate[T];
  pinned: boolean;
  created_at: string;
}

export interface StageSummary {
  screen_id: string;
  template: TemplateId;
  kind?: string;
  title: string;
  crumb: string;
  pinned: boolean;
  created_at: string;
}

export type NavAction = "drill_in" | "recall" | "switch_tab" | "focus_slot" | "open_stack";
export type VoiceState = "idle" | "listening" | "transcribing" | "thinking" | "speaking";

// --- Server -> client ---
export type ServerMessage =
  | { type: "stage.sync"; active: StageScreen | null; recent: StageSummary[] }
  | { type: "stage.push"; screen: StageScreen }
  | { type: "stage.patch"; screen: StageScreen; changed_refs: string[]; undoable: boolean }
  | { type: "stage.dismiss"; screen_id: string }
  | { type: "stage.target"; screen_id: string; anchors: string[]; status_pill: string | null }
  | {
      type: "stage.nav";
      screen_id: string;
      action: NavAction;
      target_id: string | null;
      echo: string | null;
    }
  | {
      type: "stage.overlay";
      overlay_id: string;
      open: boolean;
      title: string;
      summary: string;
      lines: string[];
      confirm_label: string;
    }
  | { type: "voice.status"; state: VoiceState; pill: string | null }
  | { type: "voice.transcript"; role: "user" | "agent"; text: string; final: boolean }
  | {
      type: "voice.audio";
      turn_id: string;
      seq: number;
      sample_rate: number;
      pcm_b64: string;
      last: boolean;
    }
  | { type: "error"; message: string }
  | { type: "ping" };

// --- Client -> server ---
export type ActionKind =
  | "select_anchor"
  | "pin"
  | "unpin"
  | "dismiss"
  | "reorder_slot"
  | "apply_fix"
  | "undo"
  | "recall"
  | "switch_tab"
  | "confirm"
  | "cancel";

export type ClientMessage =
  | {
      type: "stage.action";
      screen_id: string;
      action: ActionKind;
      anchor?: string | null;
      payload?: Record<string, unknown>;
    }
  | {
      type: "client.telemetry";
      event: "opened" | "glanced" | "dismissed";
      screen_id: string;
      dwell_ms?: number | null;
    }
  | { type: "voice.text"; text: string }
  | { type: "voice.audio_start"; mime: string }
  | { type: "voice.audio_end" }
  | { type: "voice.barge_in" }
  | { type: "pong" };

export const STAGE_WS_PATH = "/api/unreleased/stage/ws";
