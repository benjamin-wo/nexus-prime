import { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "../../App";
import { type ClientMessage, type ServerMessage, STAGE_WS_PATH, type StageScreen, type TemplateId } from "./types";
import type { TemplateProps } from "./templates";
import { type MicSlotProps, StagePage } from "./StagePage";
import { backoffDelayMs } from "./useStageSocket";

vi.mock("./templates", () => {
  function MockTemplate({ screen: s, targeted, changed, onAction }: TemplateProps<TemplateId>) {
    return (
      <div data-testid="mock-template" data-template={s.template} data-screen-id={s.screen_id}>
        <h1>{s.title}</h1>
        <div data-testid="targeted">{[...targeted].join(",")}</div>
        <div data-testid="changed">{[...changed].join(",")}</div>
        <button type="button" onClick={() => onAction({ action: "select_anchor", anchor: "#1" })}>
          Tap #1
        </button>
      </div>
    );
  }
  return {
    TEMPLATES: {
      visual_moodboard: MockTemplate,
      side_by_side_comparison: MockTemplate,
      deep_dive_reader: MockTemplate,
      itinerary_timeline: MockTemplate,
    },
  };
});

class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: FakeWebSocket[] = [];

  readonly OPEN = FakeWebSocket.OPEN;
  readyState = FakeWebSocket.CONNECTING;
  url: string;
  sent: Array<string | Blob | ArrayBuffer> = [];

  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(data: string | Blob | ArrayBuffer) {
    this.sent.push(data);
  }

  close() {
    this.readyState = FakeWebSocket.CLOSED;
  }

  emitOpen() {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.(new Event("open"));
  }

  emitMessage(msg: ServerMessage) {
    this.onmessage?.(new MessageEvent("message", { data: JSON.stringify(msg) }));
  }

  emitClose() {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.(new CloseEvent("close"));
  }

  sentJson(): ClientMessage[] {
    return this.sent.filter((item): item is string => typeof item === "string").map((s) => JSON.parse(s) as ClientMessage);
  }
}

function makeScreen(id: string, template: TemplateId, crumb: string, title: string, pinned = false): StageScreen {
  if (template === "visual_moodboard") {
    return {
      screen_id: id,
      template: "visual_moodboard",
      title,
      glasses_chip: crumb,
      crumb,
      anchors: [],
      payload: { layout: "2x2", items: [] },
      pinned,
      created_at: "2026-03-01T00:00:00Z",
    };
  }
  return {
    screen_id: id,
    template: "side_by_side_comparison",
    title,
    glasses_chip: crumb,
    crumb,
    anchors: [],
    payload: { columns: [], metrics: [] },
    pinned,
    created_at: "2026-03-01T00:00:00Z",
  };
}

describe("StagePage", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders empty state, placeholder mic button, and sends voice.text from the text box", () => {
    render(<StagePage WebSocketImpl={FakeWebSocket as unknown as typeof WebSocket} />);
    const ws = FakeWebSocket.instances[0];
    expect(ws.url).toMatch(new RegExp(`^wss?://[^/]+${STAGE_WS_PATH}$`));

    // Disconnected banner shown before open.
    expect(screen.getByText(/Connection lost/i)).toBeInTheDocument();

    act(() => ws.emitOpen());
    expect(screen.queryByText(/Connection lost/i)).toBeNull();

    // Empty listening state. jsdom has no microphone, so the mic hides and the keyboard stays.
    expect(screen.getByText(/Plan 4 days in Kyoto/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Hold to talk" })).not.toBeInTheDocument();

    // Typing into text box sends voice.text.
    const input = screen.getByRole("textbox", { name: "Message Nexus" });
    fireEvent.change(input, { target: { value: "Plan 4 days in Kyoto" } });
    fireEvent.submit(input.closest("form")!);

    expect(ws.sentJson()).toContainEqual({ type: "voice.text", text: "Plan 4 days in Kyoto" });
    expect(input).toHaveValue("");
  });

  it("renders stage.sync and moves old screen to the Recent Screens rail on stage.push", () => {
    render(<StagePage WebSocketImpl={FakeWebSocket as unknown as typeof WebSocket} />);
    const ws = FakeWebSocket.instances[0];
    act(() => ws.emitOpen());

    const moodboard = makeScreen("s1", "visual_moodboard", "Moodboard", "Kyoto Areas");
    const pinnedRecent = {
      screen_id: "s0",
      template: "deep_dive_reader" as const,
      title: "Pinned Okazaki",
      crumb: "Okazaki",
      pinned: true,
      created_at: "2026-02-28T00:00:00Z",
    };

    act(() => {
      ws.emitMessage({ type: "stage.sync", active: moodboard, recent: [pinnedRecent] });
    });

    expect(screen.getByRole("heading", { name: "Kyoto Areas" })).toBeInTheDocument();

    // Template onAction sends stage.action with current screen_id.
    fireEvent.click(screen.getByRole("button", { name: "Tap #1" }));
    expect(ws.sentJson()).toContainEqual({
      type: "stage.action",
      screen_id: "s1",
      action: "select_anchor",
      anchor: "#1",
    });

    // Pushing a new screen moves moodboard to the rail; pinned card stays first.
    const comparison = makeScreen("s2", "side_by_side_comparison", "Compare", "Higashiyama vs Okazaki");
    act(() => {
      ws.emitMessage({ type: "stage.push", screen: comparison });
    });

    expect(screen.getByRole("heading", { name: "Higashiyama vs Okazaki" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("Moodboard › Compare");

    const rail = screen.getByRole("region", { name: "Recent screens" });
    const cards = within(rail).getAllByRole("button").filter((b) => b.classList.contains("stage-recent-card"));
    expect(cards).toHaveLength(2);
    expect(cards[0]).toHaveTextContent("Pinned Okazaki");
    expect(cards[1]).toHaveTextContent("Kyoto Areas");

    // Opening the stack reveals voice badges #A, #B.
    expect(within(rail).queryByText("#A")).toBeNull();
    fireEvent.click(within(rail).getByRole("button", { name: /Recent screens/i }));
    expect(within(rail).getByText("#A")).toBeInTheDocument();
    expect(within(rail).getByText("#B")).toBeInTheDocument();

    // Clicking a card sends recall action with target_screen_id.
    fireEvent.click(cards[1]);
    expect(ws.sentJson()).toContainEqual({
      type: "stage.action",
      screen_id: "s2",
      action: "recall",
      payload: { target_screen_id: "s1" },
    });
  });

  it("shows the 5-second Undo chip after an undoable patch and sends undo when clicked", () => {
    vi.useFakeTimers();
    render(<StagePage WebSocketImpl={FakeWebSocket as unknown as typeof WebSocket} />);
    const ws = FakeWebSocket.instances[0];
    act(() => ws.emitOpen());

    const s1 = makeScreen("s1", "visual_moodboard", "Moodboard", "Kyoto Areas");
    act(() => ws.emitMessage({ type: "stage.sync", active: s1, recent: [] }));

    act(() => {
      ws.emitMessage({
        type: "stage.patch",
        screen: { ...s1, title: "Kyoto Areas (Updated)" },
        changed_refs: ["#1"],
        undoable: true,
      });
    });

    expect(screen.getByTestId("changed")).toHaveTextContent("#1");
    const undoBtn = screen.getByRole("button", { name: "Undo" });
    fireEvent.click(undoBtn);
    expect(ws.sentJson()).toContainEqual({
      type: "stage.action",
      screen_id: "s1",
      action: "undo",
    });

    // changed clears after 2s, undo clears after 5s.
    act(() => vi.advanceTimersByTime(2000));
    expect(screen.getByTestId("changed")).toHaveTextContent("");
    expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();

    act(() => vi.advanceTimersByTime(3000));
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("renders the confirm bottom sheet for stage.overlay and sends confirm/cancel", () => {
    render(<StagePage WebSocketImpl={FakeWebSocket as unknown as typeof WebSocket} />);
    const ws = FakeWebSocket.instances[0];
    act(() => ws.emitOpen());

    const s1 = makeScreen("s1", "visual_moodboard", "Moodboard", "Kyoto Areas");
    act(() => ws.emitMessage({ type: "stage.sync", active: s1, recent: [] }));

    act(() => {
      ws.emitMessage({
        type: "stage.overlay",
        overlay_id: "ov-42",
        open: true,
        title: "Save Kyoto March draft",
        summary: "This creates a trip draft with your 4-day plan.",
        lines: ["Basecamp: Okazaki", "4 days in late March"],
        confirm_label: "Save draft",
      });
    });

    const dialog = screen.getByRole("dialog", { name: "Save Kyoto March draft" });
    expect(dialog).toHaveTextContent("This creates a trip draft with your 4-day plan.");
    expect(dialog).toHaveTextContent("Basecamp: Okazaki");

    fireEvent.click(within(dialog).getByRole("button", { name: "Save draft" }));
    expect(ws.sentJson()).toContainEqual({
      type: "stage.action",
      screen_id: "s1",
      action: "confirm",
      payload: { overlay_id: "ov-42" },
    });

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(ws.sentJson()).toContainEqual({
      type: "stage.action",
      screen_id: "s1",
      action: "cancel",
      payload: { overlay_id: "ov-42" },
    });
  });

  it("answers ping with pong, delivers voice.audio, clears target/nav echo, and reconnects with backoff", () => {
    vi.useFakeTimers();
    const audioReceived: string[] = [];
    function TestMic({ subscribeAudio }: MicSlotProps) {
      useEffect(() => subscribeAudio((msg) => audioReceived.push(msg.turn_id)), [subscribeAudio]);
      return <button type="button">Custom mic</button>;
    }
    render(
      <StagePage
        WebSocketImpl={FakeWebSocket as unknown as typeof WebSocket}
        renderMic={(props) => <TestMic {...props} />}
      />,
    );
    const ws1 = FakeWebSocket.instances[0];
    act(() => ws1.emitOpen());

    const s1 = makeScreen("s1", "visual_moodboard", "Moodboard", "Kyoto Areas");
    act(() => ws1.emitMessage({ type: "stage.sync", active: s1, recent: [] }));

    // Keyboard fallback is collapsed behind a button when a screen is shown, and sends voice.text when opened.
    fireEvent.click(screen.getByRole("button", { name: "Toggle keyboard input" }));
    const kbdInput = screen.getByRole("textbox", { name: "Message Nexus" });
    fireEvent.change(kbdInput, { target: { value: "Compare #1 and #2" } });
    fireEvent.submit(kbdInput.closest("form")!);
    expect(ws1.sentJson()).toContainEqual({ type: "voice.text", text: "Compare #1 and #2" });

    // ping -> pong
    act(() => ws1.emitMessage({ type: "ping" }));
    expect(ws1.sentJson()).toContainEqual({ type: "pong" });

    // voice.audio -> audio subscriber
    act(() => {
      ws1.emitMessage({
        type: "voice.audio",
        turn_id: "turn-7",
        seq: 1,
        sample_rate: 24000,
        pcm_b64: "AAAA",
        last: true,
      });
    });
    expect(audioReceived).toEqual(["turn-7"]);

    // stage.target highlights anchors and clears after 1.5s; stage.nav echo clears after 1.5s.
    act(() => {
      ws1.emitMessage({
        type: "stage.target",
        screen_id: "s1",
        anchors: ["#1", "#2"],
        status_pill: "Comparing",
      });
      ws1.emitMessage({
        type: "stage.nav",
        screen_id: "s1",
        action: "switch_tab",
        target_id: "day_2",
        echo: "→ Day 2",
      });
    });
    expect(screen.getByTestId("targeted")).toHaveTextContent("#1,#2");
    expect(screen.getByText("→ Day 2")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1500));
    expect(screen.getByTestId("targeted")).toHaveTextContent("");
    expect(screen.queryByText("→ Day 2")).toBeNull();

    // Closing triggers reconnect banner and backoff reconnect.
    act(() => ws1.emitClose());
    expect(screen.getByText(/Connection lost/i)).toBeInTheDocument();
    expect(FakeWebSocket.instances).toHaveLength(1);

    act(() => vi.advanceTimersByTime(1000));
    expect(FakeWebSocket.instances).toHaveLength(2);

    // Backoff bounds: 0.5s doubling to 8s.
    expect(backoffDelayMs(0, () => 0.5)).toBe(500);
    expect(backoffDelayMs(4, () => 0.5)).toBe(8000);
    expect(backoffDelayMs(10, () => 1)).toBe(8000);
  });

  it("closes the keyboard drawer after a non-empty send and keeps it open on empty submit", () => {
    render(<StagePage WebSocketImpl={FakeWebSocket as unknown as typeof WebSocket} />);
    const ws = FakeWebSocket.instances[0];
    act(() => ws.emitOpen());

    const s1 = makeScreen("s1", "visual_moodboard", "Moodboard", "Kyoto Areas");
    act(() => ws.emitMessage({ type: "stage.sync", active: s1, recent: [] }));

    const toggleBtn = screen.getByRole("button", { name: "Toggle keyboard input" });
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");

    // Empty and whitespace-only submissions keep the drawer open and send nothing.
    const input = screen.getByRole("textbox", { name: "Message Nexus" });
    fireEvent.submit(input.closest("form")!);
    expect(screen.getByRole("textbox", { name: "Message Nexus" })).toBeInTheDocument();
    expect(ws.sentJson()).toEqual([]);

    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.submit(input.closest("form")!);
    expect(screen.getByRole("textbox", { name: "Message Nexus" })).toBeInTheDocument();
    expect(toggleBtn).toHaveAttribute("aria-expanded", "true");
    expect(ws.sentJson()).toEqual([]);

    // Non-empty submit sends voice.text, clears draft, and closes the drawer.
    fireEvent.change(input, { target: { value: "Show Okazaki" } });
    fireEvent.submit(input.closest("form")!);
    expect(ws.sentJson()).toEqual([{ type: "voice.text", text: "Show Okazaki" }]);
    expect(screen.queryByRole("textbox", { name: "Message Nexus" })).toBeNull();
    expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
  });

  it("keeps the voice pill in Speaking until the last PCM chunk drains, unless a newer active server status arrives", () => {
    const sources: Array<{ onended: (() => void) | null; stop: () => void }> = [];
    class FakeAudioContext {
      currentTime = 0;
      state = "running";
      destination = {};
      resume = vi.fn(async () => undefined);
      close = vi.fn(async () => undefined);
      createBuffer(_ch: number, len: number, sampleRate: number) {
        const data = new Float32Array(len);
        return { duration: len / sampleRate, copyToChannel: (src: Float32Array) => data.set(src), getChannelData: () => data };
      }
      createBufferSource() {
        const src = {
          buffer: null,
          onended: null as (() => void) | null,
          connect: vi.fn(),
          disconnect: vi.fn(),
          start: vi.fn(),
          stop: vi.fn(),
        };
        sources.push(src);
        return src;
      }
    }
    vi.stubGlobal("AudioContext", FakeAudioContext);

    try {
      const { container } = render(<StagePage WebSocketImpl={FakeWebSocket as unknown as typeof WebSocket} />);
      const ws = FakeWebSocket.instances[0];
      act(() => ws.emitOpen());

      const pill = container.querySelector(".stage-voice-pill")!;
      expect(pill).toHaveAttribute("data-voice-state", "idle");

      // Server flickers speaking -> idle immediately while audio frames are still playing.
      act(() => {
        ws.emitMessage({ type: "voice.status", state: "speaking", pill: null });
        ws.emitMessage({
          type: "voice.audio",
          turn_id: "turn-1",
          seq: 0,
          sample_rate: 24000,
          pcm_b64: btoa("\x00\x40\x00\x40"),
          last: false,
        });
        ws.emitMessage({ type: "voice.status", state: "idle", pill: null });
      });

      expect(pill).toHaveAttribute("data-voice-state", "speaking");
      expect(pill).toHaveTextContent("Speaking");

      // Chunk 0 ends before last=true arrives -> still Speaking.
      act(() => {
        sources[0].onended?.();
      });
      expect(pill).toHaveAttribute("data-voice-state", "speaking");

      // Final chunk (last=true) arrives and plays -> still Speaking until it ends.
      act(() => {
        ws.emitMessage({
          type: "voice.audio",
          turn_id: "turn-1",
          seq: 1,
          sample_rate: 24000,
          pcm_b64: btoa("\x00\x40\x00\x40"),
          last: true,
        });
      });
      expect(pill).toHaveAttribute("data-voice-state", "speaking");

      act(() => {
        sources[1].onended?.();
      });
      expect(pill).toHaveAttribute("data-voice-state", "idle");
      expect(pill).toHaveTextContent("Ready");

      // Newer thinking status overrides active audio immediately, and drain does not clobber it.
      act(() => {
        ws.emitMessage({
          type: "voice.audio",
          turn_id: "turn-2",
          seq: 0,
          sample_rate: 24000,
          pcm_b64: btoa("\x00\x40\x00\x40"),
          last: true,
        });
      });
      expect(pill).toHaveAttribute("data-voice-state", "speaking");

      act(() => {
        ws.emitMessage({ type: "voice.status", state: "thinking", pill: "Checking routes" });
      });
      expect(pill).toHaveAttribute("data-voice-state", "thinking");
      expect(pill).toHaveTextContent("Thinking");

      act(() => {
        sources[2].onended?.();
      });
      expect(pill).toHaveAttribute("data-voice-state", "thinking");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("/unreleased/stage route in App", () => {
  const originalWs = globalThis.WebSocket;

  beforeEach(() => {
    FakeWebSocket.instances = [];
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
  });

  afterEach(() => {
    globalThis.WebSocket = originalWs;
    window.history.pushState({}, "", "/");
  });

  it("renders StagePage full-bleed outside Shell for a signed-in member", async () => {
    const member = { user: { telegram_user_id: 2, role: "member", home_currency: "SGD", timezone: "Asia/Singapore" }, csrf_token: "c" };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = new URL(String(input), "http://localhost").pathname.replace(/^\/api/, "");
      return new Response(JSON.stringify(path === "/me" ? member : []), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    window.history.pushState({}, "", "/unreleased/stage");
    render(<App client={new QueryClient({ defaultOptions: { queries: { retry: false } } })} />);

    expect(await screen.findByText(/Plan 4 days in Kyoto/)).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
  });

  it("redirects guests away from /unreleased/stage", async () => {
    const guest = { user: { telegram_user_id: 9, role: "guest", home_currency: "SGD", timezone: "Asia/Singapore" }, csrf_token: "c" };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = new URL(String(input), "http://localhost").pathname.replace(/^\/api/, "");
      return new Response(JSON.stringify(path === "/me" ? guest : []), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    window.history.pushState({}, "", "/unreleased/stage");
    render(<App client={new QueryClient({ defaultOptions: { queries: { retry: false } } })} />);

    await waitFor(() => expect(window.location.pathname).toBe("/travel"));
  });
});
