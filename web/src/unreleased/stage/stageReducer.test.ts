import { describe, expect, it } from "vitest";

import {
  createInitialStageState,
  MAX_CACHE,
  MAX_CRUMBS,
  MAX_TRANSCRIPT,
  screenToSummary,
  stageReducer,
} from "./stageReducer";
import type { StageScreen } from "./types";

function makeMoodboard(id: string, crumb = "Moodboard", title = `Board ${id}`, pinned = false): StageScreen<"visual_moodboard"> {
  return {
    screen_id: id,
    template: "visual_moodboard",
    title,
    glasses_chip: crumb,
    crumb,
    anchors: [{ ref: "#1", entity_type: "area", entity_id: "higashiyama", label: "Higashiyama" }],
    payload: {
      layout: "2x2",
      items: [
        {
          anchor_ref: "#1",
          title: "Higashiyama",
          subtitle: "Quiet lanes",
          image_url: null,
          attribution: "",
          place_id: null,
          lat: null,
          lng: null,
        },
      ],
    },
    pinned,
    created_at: "2026-03-01T00:00:00Z",
  };
}

function makeTimeline(id: string): StageScreen<"itinerary_timeline"> {
  return {
    screen_id: id,
    template: "itinerary_timeline",
    title: "Kyoto Itinerary",
    glasses_chip: "Day 1",
    crumb: "Day 1",
    anchors: [],
    payload: {
      city: "Kyoto",
      active_day: "day_1",
      days: [
        { key: "day_1", label: "Day 1", date: "2026-03-22", slots: [] },
        { key: "day_2", label: "Day 2", date: "2026-03-23", slots: [] },
      ],
      issues: [],
    },
    pinned: false,
    created_at: "2026-03-01T00:00:00Z",
  };
}

describe("stageReducer", () => {
  it("handles stage.sync and seeds active, recent, cache and crumbs", () => {
    const s1 = makeMoodboard("s1", "Moodboard");
    const s0 = screenToSummary(makeMoodboard("s0", "Earlier"));
    const next = stageReducer(createInitialStageState(), {
      type: "stage.sync",
      active: s1,
      recent: [s0],
    });
    expect(next.active).toEqual(s1);
    expect(next.recent).toEqual([s0]);
    expect(next.cache.get("s1")).toEqual(s1);
    expect(next.crumbs).toEqual(["Moodboard"]);
  });

  it("handles stage.push by moving previous active to front of recent, deduped, and updating crumbs", () => {
    const s1 = makeMoodboard("s1", "Moodboard");
    const s2 = makeMoodboard("s2", "Compare");
    const s3 = makeMoodboard("s3", "Okazaki");
    const s4 = makeMoodboard("s4", "Day 1");
    const s5 = makeMoodboard("s5", "Day 2");

    let state = stageReducer(createInitialStageState(), {
      type: "stage.sync",
      active: s1,
      recent: [screenToSummary(s2)],
    });

    // Pushing s2 moves s1 to front of recent and removes s2 from recent.
    state = stageReducer(state, { type: "stage.push", screen: s2 });
    expect(state.active?.screen_id).toBe("s2");
    expect(state.recent.map((r) => r.screen_id)).toEqual(["s1"]);
    expect(state.transition).toBe("push");
    expect(state.crumbs).toEqual(["Moodboard", "Compare"]);

    // Pushing s1 again dedupes s1 out of recent and puts s2 at front.
    state = stageReducer(state, { type: "stage.push", screen: s1 });
    expect(state.recent.map((r) => r.screen_id)).toEqual(["s2"]);

    // Pushing past MAX_CRUMBS keeps only the last 4 crumbs.
    state = stageReducer(state, { type: "stage.push", screen: s3 });
    state = stageReducer(state, { type: "stage.push", screen: s4 });
    state = stageReducer(state, { type: "stage.push", screen: s5 });
    expect(state.crumbs).toHaveLength(MAX_CRUMBS);
    expect(state.crumbs).toEqual(["Moodboard", "Okazaki", "Day 1", "Day 2"]);
  });

  it("caps client-side snapshot cache at 8 screens", () => {
    let state = createInitialStageState();
    for (let i = 1; i <= 10; i++) {
      state = stageReducer(state, {
        type: "stage.push",
        screen: makeMoodboard(`s${i}`, `C${i}`),
      });
    }
    expect(state.cache.size).toBe(MAX_CACHE);
    expect(state.cache.has("s1")).toBe(false);
    expect(state.cache.has("s2")).toBe(false);
    expect(state.cache.has("s10")).toBe(true);
  });

  it("handles stage.target and clears targeted on clear.targeted or next push/patch for that screen", () => {
    const s1 = makeMoodboard("s1");
    let state = stageReducer(createInitialStageState(), {
      type: "stage.sync",
      active: s1,
      recent: [],
    });

    state = stageReducer(state, {
      type: "stage.target",
      screen_id: "s1",
      anchors: ["#1", "#2"],
      status_pill: "Comparing #1 and #2",
    });
    expect([...state.targeted]).toEqual(["#1", "#2"]);
    expect(state.voice.pill).toBe("Comparing #1 and #2");

    // Patching the targeted screen clears targeted.
    state = stageReducer(state, {
      type: "stage.patch",
      screen: { ...s1, title: "Updated" },
      changed_refs: ["#1"],
      undoable: true,
    });
    expect(state.targeted.size).toBe(0);
    expect([...state.changed]).toEqual(["#1"]);
    expect(state.undo).toBe(true);

    // clear.changed and clear.undo reset transient indicators.
    state = stageReducer(state, { type: "clear.changed" });
    state = stageReducer(state, { type: "clear.undo" });
    expect(state.changed.size).toBe(0);
    expect(state.undo).toBe(false);
  });

  it("handles stage.dismiss for active and recent screens", () => {
    const s1 = makeMoodboard("s1");
    const s2 = makeMoodboard("s2");
    let state = stageReducer(createInitialStageState(), {
      type: "stage.sync",
      active: s2,
      recent: [screenToSummary(s1)],
    });

    state = stageReducer(state, { type: "stage.dismiss", screen_id: "s1" });
    expect(state.recent).toEqual([]);
    expect(state.active?.screen_id).toBe("s2");

    state = stageReducer(state, { type: "stage.dismiss", screen_id: "s2" });
    expect(state.active).toBeNull();
    expect(state.cache.has("s2")).toBe(false);
  });

  it("handles stage.nav recall from cache instantly, open_stack, switch_tab and echo", () => {
    const s1 = makeMoodboard("s1", "Moodboard");
    const s2 = makeTimeline("s2");

    let state = stageReducer(createInitialStageState(), {
      type: "stage.sync",
      active: s1,
      recent: [],
    });
    state = stageReducer(state, { type: "stage.push", screen: s2 });
    expect(state.active?.screen_id).toBe("s2");

    // switch_tab updates active_day and sets navEcho.
    state = stageReducer(state, {
      type: "stage.nav",
      screen_id: "s2",
      action: "switch_tab",
      target_id: "day_2",
      echo: "→ Day 2",
    });
    expect(state.navEcho).toBe("→ Day 2");
    expect((state.active as StageScreen<"itinerary_timeline">).payload.active_day).toBe("day_2");

    // open_stack opens the recent rail.
    state = stageReducer(state, {
      type: "stage.nav",
      screen_id: "s2",
      action: "open_stack",
      target_id: null,
      echo: "Recent screens",
    });
    expect(state.stackOpen).toBe(true);

    // recall from cache shows s1 immediately and moves s2 to front of recent.
    state = stageReducer(state, {
      type: "stage.nav",
      screen_id: "s2",
      action: "recall",
      target_id: "s1",
      echo: "← Moodboard",
    });
    expect(state.active?.screen_id).toBe("s1");
    expect(state.recent.map((r) => r.screen_id)).toEqual(["s2"]);
    expect(state.transition).toBe("recall");
    expect(state.stackOpen).toBe(false);

    state = stageReducer(state, { type: "clear.navEcho" });
    expect(state.navEcho).toBeNull();
  });

  it("handles stage.overlay open and close", () => {
    const overlayMsg = {
      type: "stage.overlay" as const,
      overlay_id: "ov-1",
      open: true,
      title: "Save draft",
      summary: "Save Kyoto March draft?",
      lines: ["4 days", "Basecamp: Okazaki"],
      confirm_label: "Save draft",
    };
    let state = stageReducer(createInitialStageState(), overlayMsg);
    expect(state.overlay).toEqual(overlayMsg);

    state = stageReducer(state, { ...overlayMsg, open: false });
    expect(state.overlay).toBeNull();
  });

  it("handles voice.status, voice.transcript (last 6), voice.audio, error, and ping", () => {
    let state = stageReducer(createInitialStageState(), {
      type: "voice.status",
      state: "listening",
      pill: "Listening…",
    });
    expect(state.voice).toEqual({ state: "listening", pill: "Listening…" });

    // Interim transcript is replaced by final transcript for same role.
    state = stageReducer(state, { type: "voice.transcript", role: "user", text: "Plan", final: false });
    state = stageReducer(state, { type: "voice.transcript", role: "user", text: "Plan 4 days", final: true });
    expect(state.transcript).toHaveLength(1);
    expect(state.transcript[0]?.text).toBe("Plan 4 days");

    for (let i = 0; i < 8; i++) {
      state = stageReducer(state, {
        type: "voice.transcript",
        role: i % 2 === 0 ? "agent" : "user",
        text: `Line ${i}`,
        final: true,
      });
    }
    expect(state.transcript).toHaveLength(MAX_TRANSCRIPT);
    expect(state.transcript[0]?.text).toBe("Line 2");
    expect(state.transcript[MAX_TRANSCRIPT - 1]?.text).toBe("Line 7");

    // voice.audio and ping leave state untouched.
    const beforeAudio = state;
    expect(
      stageReducer(state, {
        type: "voice.audio",
        turn_id: "t1",
        seq: 0,
        sample_rate: 24000,
        pcm_b64: "AAAA",
        last: true,
      }),
    ).toBe(beforeAudio);
    expect(stageReducer(state, { type: "ping" })).toBe(beforeAudio);

    // error sets and clears.
    state = stageReducer(state, { type: "error", message: "Something went wrong" });
    expect(state.error).toBe("Something went wrong");
    state = stageReducer(state, { type: "clear.error" });
    expect(state.error).toBeNull();

    // ws.open and ws.close toggle connected.
    state = stageReducer(state, { type: "ws.open" });
    expect(state.connected).toBe(true);
    state = stageReducer(state, { type: "ws.close" });
    expect(state.connected).toBe(false);
  });

  it("holds speaking while client audio plays, exits on drain/stop, and lets newer listening/transcribing/thinking win immediately", () => {
    let state = createInitialStageState();

    // Server sends speaking, audio starts, server immediately sends idle -> stays speaking.
    state = stageReducer(state, { type: "voice.status", state: "speaking", pill: null });
    state = stageReducer(state, { type: "voice.audio.start" });
    state = stageReducer(state, { type: "voice.status", state: "idle", pill: null });
    expect(state.audioPlaying).toBe(true);
    expect(state.voice.state).toBe("speaking");

    // When PCM player drains after last=true, pill settles to idle.
    state = stageReducer(state, { type: "voice.audio.drain" });
    expect(state.audioPlaying).toBe(false);
    expect(state.voice.state).toBe("idle");

    // Newer listening/transcribing/thinking status wins immediately over active playback.
    for (const nextStatus of ["listening", "transcribing", "thinking"] as const) {
      state = stageReducer(state, { type: "voice.audio.start" });
      expect(state.voice.state).toBe("speaking");

      state = stageReducer(state, { type: "voice.status", state: nextStatus, pill: `${nextStatus}…` });
      expect(state.voice.state).toBe(nextStatus);
      expect(state.audioPlaying).toBe(false);

      // A stale drain from old audio must not overwrite the newer server status.
      const afterDrain = stageReducer(state, { type: "voice.audio.drain" });
      expect(afterDrain).toBe(state);
      expect(afterDrain.voice.state).toBe(nextStatus);
    }

    // Barge-in (voice.audio.stop) immediately clears speaking.
    state = stageReducer(state, { type: "voice.audio.start" });
    expect(state.voice.state).toBe("speaking");
    state = stageReducer(state, { type: "voice.audio.stop" });
    expect(state.audioPlaying).toBe(false);
    expect(state.voice.state).toBe("idle");
  });
});
