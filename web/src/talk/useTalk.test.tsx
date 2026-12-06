import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { NO_MIC_HINT } from "../useVoiceRecorder";
import { SpeechQueue } from "./speechQueue";
import { CUT_OFF, NOTHING_HEARD, useTalk, type TalkOptions } from "./useTalk";

// A stand-in for the browser's recorder, as in ChatDrawer.voice.test.tsx.
class FakeRecorder {
  static isTypeSupported(type: string) {
    return type === "audio/webm;codecs=opus";
  }
  static empty = false;
  state: "inactive" | "recording" = "inactive";
  mimeType: string;
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(
    public stream: MediaStream,
    options?: { mimeType?: string },
  ) {
    this.mimeType = options?.mimeType ?? "";
  }
  start() {
    this.state = "recording";
  }
  stop() {
    this.state = "inactive";
    if (!FakeRecorder.empty) this.ondataavailable?.({ data: new Blob(["voice"], { type: this.mimeType }) });
    this.onstop?.();
  }
}

const track = { stop: vi.fn() };
const stream = { getTracks: () => [track] } as unknown as MediaStream;

function mic(getUserMedia: () => Promise<MediaStream> = async () => stream) {
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  Object.defineProperty(navigator, "mediaDevices", { value: { getUserMedia: vi.fn(getUserMedia) }, configurable: true });
}

/** A queue that "plays" until the test ends it or it is stopped. */
class FakeQueue extends SpeechQueue {
  spoken: string[] = [];
  stops = 0;
  private finish: (() => void) | null = null;
  override speak(text: string): Promise<void> {
    this.spoken.push(text);
    return new Promise((resolve) => {
      this.finish = resolve;
    });
  }
  override stop(): void {
    this.stops++;
    this.finish?.();
    this.finish = null;
  }
  end() {
    this.finish?.();
  }
}

const frame = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;

/** The server: POST /api/chat/talk answers with a stream the test writes to; /api/chat/stop is counted. */
function server() {
  const encoder = new TextEncoder();
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const calls: { url: string; init?: RequestInit }[] = [];
  let talkAnswer: (() => Response) | null = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push({ url, init });
    if (url === "/api/chat/talk") {
      if (talkAnswer) return talkAnswer();
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          controller = c;
        },
      });
      return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
    }
    return new Response(null, { status: 204 });
  });
  return {
    calls,
    send: (text: string) => controller.enqueue(encoder.encode(text)),
    fail: () => controller.error(new Error("connection reset")),
    refuseWith: (status: number, detail: string) => {
      talkAnswer = () => new Response(JSON.stringify({ detail }), { status, headers: { "Content-Type": "application/json" } });
    },
    stops: () => calls.filter((c) => c.url === "/api/chat/stop").length,
  };
}

function setup(options: Partial<TalkOptions> = {}) {
  const queue = new FakeQueue();
  const hook = renderHook((props: Partial<TalkOptions>) => useTalk({ queue, ...options, ...props }), { initialProps: {} });
  return { queue, hook, result: hook.result };
}

/** Tap to listen, wait for the mic, tap to send. */
async function record(result: { current: ReturnType<typeof useTalk> }) {
  act(() => result.current.tap());
  expect(result.current.state).toBe("listening");
  await waitFor(() => expect(navigator.mediaDevices.getUserMedia).toHaveBeenCalled());
  await act(async () => {}); // the recorder is running
  act(() => result.current.tap());
}

beforeEach(() => {
  track.stop.mockClear();
  FakeRecorder.empty = false;
});
afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, "mediaDevices");
});

describe("useTalk", () => {
  it("goes idle → listening → sending → working → speaking → idle", async () => {
    mic();
    const srv = server();
    const views: string[] = [];
    const { queue, result } = setup({ onView: (v) => views.push(v.view_id) });
    expect(result.current.state).toBe("idle");

    await record(result);
    await waitFor(() => expect(result.current.state).toBe("sending"));
    const talk = srv.calls.find((c) => c.url === "/api/chat/talk")!;
    expect(talk.init).toMatchObject({ method: "POST", credentials: "same-origin" });
    expect((talk.init?.body as FormData).get("audio")).toBeInstanceOf(Blob);
    expect(track.stop).toHaveBeenCalled(); // the mic is let go

    srv.send(frame("heard", { text: "how's my month" }));
    await waitFor(() => expect(result.current.state).toBe("working"));
    expect(result.current.heard).toBe("how's my month");

    srv.send(frame("step", { label: "Looking at your month", state: "running" }));
    await waitFor(() => expect(result.current.step).toBe("Looking at your month"));
    srv.send(
      frame("view.show", {
        view_id: "finance.month_outlook",
        view: "finance.month_outlook",
        version: 1,
        focus: true,
        summary: null,
        params: { month: "2026-11" },
        topic: "November",
        as_of: "2026-11-15T10:00:00Z",
        message_id: "m1",
      }),
    );
    srv.send(frame("replies", [{ text: "You're on track. Dining has $80 left.", buttons: [] }]));
    await waitFor(() => expect(result.current.state).toBe("speaking"));
    expect(result.current.reply).toBe("You're on track. Dining has $80 left.");
    expect(result.current.step).toBeNull();
    expect(views).toEqual(["finance.month_outlook"]);
    expect(queue.spoken).toEqual(["You're on track. Dining has $80 left."]);

    act(() => queue.end());
    await waitFor(() => expect(result.current.state).toBe("idle"));
    expect(srv.stops()).toBe(0);
  });

  it("muted, goes back to idle when the reply arrives without speaking", async () => {
    mic();
    const srv = server();
    const replies = vi.fn();
    const { queue, result } = setup({ muted: true, onReplies: replies });
    await record(result);
    await waitFor(() => expect(result.current.state).toBe("sending"));
    srv.send(frame("heard", { text: "hi" }) + frame("replies", [{ text: "Hello.", buttons: [] }]));
    await waitFor(() => expect(result.current.reply).toBe("Hello."));
    expect(result.current.state).toBe("idle");
    expect(queue.spoken).toEqual([]);
    expect(replies).toHaveBeenCalledWith([{ text: "Hello.", buttons: [] }]);
  });

  it("muting while it speaks silences it", async () => {
    mic();
    const srv = server();
    const { queue, result, hook } = setup();
    await record(result);
    await waitFor(() => expect(result.current.state).toBe("sending"));
    srv.send(frame("replies", [{ text: "Hello.", buttons: [] }]));
    await waitFor(() => expect(result.current.state).toBe("speaking"));
    hook.rerender({ muted: true });
    await waitFor(() => expect(result.current.state).toBe("idle"));
    expect(queue.stops).toBeGreaterThan(0);
  });

  it("a tap while speaking stops the speech and the turn", async () => {
    mic();
    const srv = server();
    const { queue, result } = setup();
    await record(result);
    await waitFor(() => expect(result.current.state).toBe("sending"));
    srv.send(frame("replies", [{ text: "A long answer.", buttons: [] }]));
    await waitFor(() => expect(result.current.state).toBe("speaking"));
    act(() => result.current.tap());
    expect(result.current.state).toBe("idle");
    expect(queue.stops).toBeGreaterThan(0);
    await waitFor(() => expect(srv.stops()).toBe(1));
    const stop = srv.calls.find((c) => c.url === "/api/chat/stop")!;
    expect(stop.init?.method).toBe("POST");
  });

  it("a tap while working asks the turn to stop and shows, but doesn't speak, its reply", async () => {
    mic();
    const srv = server();
    const { queue, result } = setup();
    await record(result);
    await waitFor(() => expect(result.current.state).toBe("sending"));
    srv.send(frame("heard", { text: "plan my trip" }));
    await waitFor(() => expect(result.current.state).toBe("working"));
    act(() => result.current.tap());
    expect(result.current.stopping).toBe(true);
    await waitFor(() => expect(srv.stops()).toBe(1));
    srv.send(frame("replies", [{ text: "Stopped. I'd looked at flights.", buttons: [] }]));
    await waitFor(() => expect(result.current.state).toBe("idle"));
    expect(result.current.reply).toBe("Stopped. I'd looked at flights.");
    expect(result.current.stopping).toBe(false);
    expect(queue.spoken).toEqual([]);
  });

  it("shows the server's refusal, a broken stream and the error event, then is idle", async () => {
    mic();
    const srv = server();
    const { result } = setup();
    srv.refuseWith(429, "Too many at once.");
    await record(result);
    await waitFor(() => expect(result.current.error).toBe("Too many at once."));
    expect(result.current.state).toBe("idle");

    const again = server();
    await record(result);
    await waitFor(() => expect(result.current.state).toBe("sending"));
    expect(result.current.error).toBeNull(); // cleared by the new turn
    again.send(frame("heard", { text: "hi" }));
    await waitFor(() => expect(result.current.state).toBe("working"));
    again.fail();
    await waitFor(() => expect(result.current.error).toBe(CUT_OFF));
    expect(result.current.state).toBe("idle");

    const third = server();
    await record(result);
    await waitFor(() => expect(result.current.state).toBe("sending"));
    third.send(frame("error", { detail: "Couldn't make that out — mind typing it?" }));
    await waitFor(() => expect(result.current.error).toBe("Couldn't make that out — mind typing it?"));
    expect(result.current.state).toBe("idle");
  });

  it("says when there is no mic, or nothing was recorded", async () => {
    mic(async () => {
      throw new DOMException("denied", "NotAllowedError");
    });
    server();
    const { result } = setup();
    act(() => result.current.tap());
    await waitFor(() => expect(result.current.error).toBe(NO_MIC_HINT));
    expect(result.current.state).toBe("idle");

    mic();
    FakeRecorder.empty = true;
    await record(result);
    await waitFor(() => expect(result.current.error).toBe(NOTHING_HEARD));
    expect(result.current.state).toBe("idle");
  });

  it("cancel throws a recording away and sends nothing", async () => {
    mic();
    const srv = server();
    const { result } = setup();
    act(() => result.current.tap());
    await waitFor(() => expect(navigator.mediaDevices.getUserMedia).toHaveBeenCalled());
    await act(async () => {});
    act(() => result.current.cancel());
    expect(result.current.state).toBe("idle");
    await act(async () => {});
    expect(srv.calls).toEqual([]);
    expect(track.stop).toHaveBeenCalled();
  });
});
