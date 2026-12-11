import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ClientMessage, VoiceState } from "../types";
import { MicButton } from "./MicButton";
import { PcmPlayer, type VoiceAudioMessage } from "./pcmPlayer";
import { MicRecorder } from "./recorder";
import { useVoice, type UseVoiceResult } from "./useVoice";

// --- Helpers & Web Audio / MediaRecorder mocks ---

function encodeInt16Base64(samples: number[]): string {
  const bytes = new Uint8Array(samples.length * 2);
  const view = new DataView(bytes.buffer);
  for (let i = 0; i < samples.length; i++) {
    view.setInt16(i * 2, samples[i], true);
  }
  let bin = "";
  for (let i = 0; i < bytes.length; i++) {
    bin += String.fromCharCode(bytes[i]);
  }
  return btoa(bin);
}

function makeAudioMsg(
  turnId: string,
  seq: number,
  sampleCount: number,
  opts: { sampleRate?: number; last?: boolean; value?: number } = {},
): VoiceAudioMessage {
  const samples = Array.from({ length: sampleCount }, () => opts.value ?? 16384);
  return {
    type: "voice.audio",
    turn_id: turnId,
    seq,
    sample_rate: opts.sampleRate ?? 24000,
    pcm_b64: encodeInt16Base64(samples),
    last: opts.last ?? false,
  };
}

interface MockBuffer {
  numberOfChannels: number;
  length: number;
  sampleRate: number;
  duration: number;
  data: Float32Array;
  copyToChannel: (src: Float32Array, ch: number) => void;
  getChannelData: (ch: number) => Float32Array;
}

class MockBufferSource {
  buffer: MockBuffer | null = null;
  onended: (() => void) | null = null;
  startedAt: number | null = null;
  stopped = false;
  connected = false;

  connect(): void {
    this.connected = true;
  }

  disconnect(): void {
    this.connected = false;
  }

  start(when = 0): void {
    this.startedAt = when;
  }

  stop(): void {
    this.stopped = true;
  }

  finish(): void {
    this.onended?.();
  }
}

let mockRmsValue = 0;
const audioContexts: MockAudioContext[] = [];

class MockAudioContext {
  sampleRate = 48000;
  currentTime = 1.0;
  state: AudioContextState = "suspended";
  destination = {};
  sources: MockBufferSource[] = [];
  buffers: MockBuffer[] = [];
  resumeCalls = 0;
  closed = false;

  constructor() {
    audioContexts.push(this);
  }

  resume = vi.fn(async () => {
    this.resumeCalls += 1;
    this.state = "running";
  });

  close = vi.fn(async () => {
    this.closed = true;
    this.state = "closed";
  });

  createBuffer(channels: number, length: number, sampleRate: number): MockBuffer {
    const data = new Float32Array(length);
    const buf: MockBuffer = {
      numberOfChannels: channels,
      length,
      sampleRate,
      duration: length / sampleRate,
      data,
      copyToChannel: (src) => {
        data.set(src);
      },
      getChannelData: () => data,
    };
    this.buffers.push(buf);
    return buf;
  }

  createBufferSource(): MockBufferSource {
    const src = new MockBufferSource();
    this.sources.push(src);
    return src;
  }

  createMediaStreamSource(): { connect: ReturnType<typeof vi.fn> } {
    return { connect: vi.fn() };
  }

  createAnalyser(): {
    fftSize: number;
    getFloatTimeDomainData: (arr: Float32Array) => void;
  } {
    return {
      fftSize: 256,
      getFloatTimeDomainData: (arr: Float32Array) => {
        arr.fill(mockRmsValue);
      },
    };
  }
}

const mediaRecorders: MockMediaRecorder[] = [];
let supportedMimes = new Set<string>(["audio/webm;codecs=opus", "audio/mp4"]);

class MockMediaRecorder {
  static isTypeSupported(mime: string): boolean {
    return supportedMimes.has(mime);
  }

  readonly stream: MediaStream;
  readonly mimeType: string;
  state: "inactive" | "recording" = "inactive";
  timeslice: number | undefined;
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  finalChunkBytes: Uint8Array | null = new Uint8Array([9, 9, 9]);

  constructor(stream: MediaStream, options?: MediaRecorderOptions) {
    this.stream = stream;
    this.mimeType = options?.mimeType ?? "audio/webm";
    mediaRecorders.push(this);
  }

  start(timeslice?: number): void {
    this.timeslice = timeslice;
    this.state = "recording";
  }

  emitChunk(bytes: Uint8Array): void {
    this.ondataavailable?.({ data: new Blob([bytes.slice()], { type: this.mimeType }) });
  }

  stop(): void {
    if (this.state === "inactive") return;
    this.state = "inactive";
    if (this.finalChunkBytes) {
      this.emitChunk(this.finalChunkBytes);
    }
    this.onstop?.();
  }
}

let trackStopSpy = vi.fn();
let getUserMediaMock = vi.fn();

function installMocks(): void {
  audioContexts.length = 0;
  mediaRecorders.length = 0;
  mockRmsValue = 0;
  supportedMimes = new Set(["audio/webm;codecs=opus", "audio/mp4"]);
  trackStopSpy = vi.fn();

  const fakeStream = {
    getTracks: () => [{ stop: trackStopSpy }],
  } as unknown as MediaStream;

  getUserMediaMock = vi.fn(async () => fakeStream);

  vi.stubGlobal("AudioContext", MockAudioContext);
  vi.stubGlobal("MediaRecorder", MockMediaRecorder);
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: getUserMediaMock },
  });
}

beforeEach(() => {
  installMocks();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

// --- 1. PcmPlayer tests ---

describe("PcmPlayer", () => {
  it("schedules frames back-to-back at message sample_rate and fires onIdle after last buffer ends", () => {
    const onIdle = vi.fn();
    const player = new PcmPlayer({ onIdle });
    player.unlock();

    // 2400 samples @ 24000 Hz = 0.1s; 4800 samples @ 24000 Hz = 0.2s.
    player.enqueue(makeAudioMsg("turn-1", 0, 2400, { sampleRate: 24000, value: 16384 }));
    player.enqueue(makeAudioMsg("turn-1", 1, 4800, { sampleRate: 24000, last: true, value: -32768 }));

    expect(audioContexts).toHaveLength(1);
    const ctx = audioContexts[0];
    expect(ctx.sampleRate).toBe(48000);
    expect(ctx.buffers).toHaveLength(2);
    expect(ctx.buffers[0].sampleRate).toBe(24000);
    expect(ctx.buffers[0].data[0]).toBeCloseTo(0.5, 4);
    expect(ctx.buffers[1].data[0]).toBeCloseTo(-1.0, 4);

    // First starts at currentTime (1.0) + 0.05 = 1.05; second starts seamlessly at 1.15.
    expect(ctx.sources).toHaveLength(2);
    expect(ctx.sources[0].startedAt).toBeCloseTo(1.05, 6);
    expect(ctx.sources[1].startedAt).toBeCloseTo(1.15, 6);
    expect(player.isPlaying()).toBe(true);

    // Ending first buffer does not trigger onIdle yet.
    ctx.sources[0].finish();
    expect(player.isPlaying()).toBe(true);
    expect(onIdle).not.toHaveBeenCalled();

    // Ending last buffer marks player idle and calls onIdle.
    ctx.sources[1].finish();
    expect(player.isPlaying()).toBe(false);
    expect(onIdle).toHaveBeenCalledTimes(1);
  });

  it("stops all scheduled sources immediately and drops late frames for the stopped turn", () => {
    const onIdle = vi.fn();
    const player = new PcmPlayer({ onIdle });

    player.enqueue(makeAudioMsg("turn-1", 0, 2400));
    player.enqueue(makeAudioMsg("turn-1", 1, 2400));
    const ctx = audioContexts[0];
    expect(ctx.sources).toHaveLength(2);

    player.stop();
    expect(player.isPlaying()).toBe(false);
    expect(ctx.sources[0].stopped).toBe(true);
    expect(ctx.sources[1].stopped).toBe(true);
    expect(onIdle).not.toHaveBeenCalled();

    // Late frame from dropped turn-1 is ignored.
    player.enqueue(makeAudioMsg("turn-1", 2, 2400));
    expect(ctx.sources).toHaveLength(2);
    expect(player.isPlaying()).toBe(false);

    // New turn-2 is accepted and starts cleanly at currentTime + 0.05.
    ctx.currentTime = 2.0;
    player.enqueue(makeAudioMsg("turn-2", 0, 2400));
    expect(ctx.sources).toHaveLength(3);
    expect(ctx.sources[2].startedAt).toBeCloseTo(2.05, 6);
    expect(player.isPlaying()).toBe(true);
  });

  it("fires onStart on first audio frame and waits for last=true before firing onIdle/onDrain (including empty last sentinel)", () => {
    const onStart = vi.fn();
    const onIdle = vi.fn();
    const onDrain = vi.fn();
    const player = new PcmPlayer({ onStart, onIdle, onDrain });

    // Chunk 0 (last=false) starts playback and finishes before chunk 1 arrives.
    player.enqueue(makeAudioMsg("turn-1", 0, 2400, { last: false }));
    expect(onStart).toHaveBeenCalledTimes(1);
    expect(onStart).toHaveBeenCalledWith("turn-1");

    const ctx = audioContexts[0];
    ctx.sources[0].finish();
    expect(player.isPlaying()).toBe(true);
    expect(onIdle).not.toHaveBeenCalled();
    expect(onDrain).not.toHaveBeenCalled();

    // Empty last=true sentinel drains the already-finished turn immediately.
    player.enqueue({
      type: "voice.audio",
      turn_id: "turn-1",
      seq: 1,
      sample_rate: 24000,
      pcm_b64: "",
      last: true,
    });
    expect(player.isPlaying()).toBe(false);
    expect(onIdle).toHaveBeenCalledTimes(1);
    expect(onDrain).toHaveBeenCalledTimes(1);
  });
});

// --- 2. MicRecorder tests ---

describe("MicRecorder", () => {
  it("picks best supported mime, uses 250ms timeslice, and stops tracks on stop", async () => {
    supportedMimes = new Set(["audio/ogg;codecs=opus", "audio/mp4"]);
    const chunks: Blob[] = [];
    const recorder = new MicRecorder();

    await recorder.start((blob) => chunks.push(blob));

    expect(getUserMediaMock).toHaveBeenCalledWith({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
    expect(recorder.mime).toBe("audio/ogg;codecs=opus");
    expect(mediaRecorders[0].timeslice).toBe(250);

    mediaRecorders[0].emitChunk(new Uint8Array([1, 2, 3]));
    expect(chunks).toHaveLength(1);

    await recorder.stop();
    // Final chunk emitted on stop + tracks stopped.
    expect(chunks).toHaveLength(2);
    expect(trackStopSpy).toHaveBeenCalledTimes(1);
  });

  it("adapts silence threshold to first 300ms ambient noise and fires onSilence after 900ms post-speech", async () => {
    vi.useFakeTimers();
    const levels: number[] = [];
    const onSilence = vi.fn();
    const recorder = new MicRecorder({ onLevel: (l) => levels.push(l), onSilence });

    // Ambient noise = 0.03 during first 300ms -> threshold = 0.03 * 2.2 + 0.01 = 0.076.
    mockRmsValue = 0.03;
    await recorder.start(() => undefined);

    vi.advanceTimersByTime(300);
    expect(levels.length).toBeGreaterThanOrEqual(6);
    expect(onSilence).not.toHaveBeenCalled();

    // Even 1500ms of ambient noise without speech must NOT trigger onSilence.
    vi.advanceTimersByTime(1500);
    expect(onSilence).not.toHaveBeenCalled();

    // Speech above threshold (0.2 > 0.076).
    mockRmsValue = 0.2;
    vi.advanceTimersByTime(200);
    expect(onSilence).not.toHaveBeenCalled();

    // Back to ambient (0.03 < 0.076): 850ms is not yet enough, 900ms triggers onSilence once.
    mockRmsValue = 0.03;
    vi.advanceTimersByTime(850);
    expect(onSilence).not.toHaveBeenCalled();

    vi.advanceTimersByTime(50);
    expect(onSilence).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(1000);
    expect(onSilence).toHaveBeenCalledTimes(1);

    await recorder.stop();
  });
});

// --- 3. useVoice hook tests ---

describe("useVoice", () => {
  function setupHook(initialVoiceState: VoiceState = "idle") {
    const events: string[] = [];
    const playbackEvents: string[] = [];
    const sent: ClientMessage[] = [];
    const binaries: (Blob | ArrayBuffer)[] = [];
    let audioCb: ((msg: VoiceAudioMessage) => void) | null = null;

    const send = vi.fn((msg: ClientMessage) => {
      sent.push(msg);
      events.push(msg.type);
    });
    const sendBinary = vi.fn((data: Blob | ArrayBuffer) => {
      binaries.push(data);
      events.push("binary");
    });
    const subscribeAudio = vi.fn((cb: (msg: VoiceAudioMessage) => void) => {
      audioCb = cb;
      return () => {
        audioCb = null;
      };
    });
    const onAudioPlayback = vi.fn((ev: string) => {
      playbackEvents.push(ev);
    });

    const hook = renderHook(
      ({ voiceState }: { voiceState: VoiceState }) =>
        useVoice({ send, sendBinary, subscribeAudio, voiceState, onAudioPlayback }),
      { initialProps: { voiceState: initialVoiceState } },
    );

    return {
      hook,
      events,
      playbackEvents,
      sent,
      binaries,
      send,
      sendBinary,
      onAudioPlayback,
      emitAudio: (msg: VoiceAudioMessage) => audioCb?.(msg),
    };
  }

  it("sends audio_start -> binary chunks -> final chunk -> audio_end in order", async () => {
    const { hook, events, sent } = setupHook("idle");

    await act(async () => {
      await hook.result.current.start();
    });
    expect(hook.result.current.mode).toBe("hold");

    act(() => {
      mediaRecorders[0].emitChunk(new Uint8Array([1, 2]));
      mediaRecorders[0].emitChunk(new Uint8Array([3, 4]));
    });

    await act(async () => {
      await hook.result.current.stop();
    });

    expect(hook.result.current.mode).toBe("idle");
    expect(sent[0]).toEqual({ type: "voice.audio_start", mime: "audio/webm;codecs=opus" });
    expect(sent[sent.length - 1]).toEqual({ type: "voice.audio_end" });
    // Order: audio_start, chunk1, chunk2, finalChunk (from stop), audio_end.
    expect(events).toEqual([
      "voice.audio_start",
      "binary",
      "binary",
      "binary",
      "voice.audio_end",
    ]);
  });

  it("sends voice.barge_in before voice.audio_start and stops player when audio is playing", async () => {
    const { hook, events, emitAudio } = setupHook("speaking");

    // Enqueue audio so PcmPlayer is actively playing.
    act(() => {
      emitAudio(makeAudioMsg("turn-agent", 0, 4800));
    });
    const playerCtx = audioContexts[0];
    expect(playerCtx.sources[0].stopped).toBe(false);

    await act(async () => {
      await hook.result.current.start();
    });

    // Player stopped immediately, barge_in sent strictly before audio_start.
    expect(playerCtx.sources[0].stopped).toBe(true);
    expect(events.slice(0, 2)).toEqual(["voice.barge_in", "voice.audio_start"]);

    // Late frames for interrupted turn are dropped.
    act(() => {
      emitAudio(makeAudioMsg("turn-agent", 1, 4800));
    });
    expect(playerCtx.sources).toHaveLength(1);
  });

  it("auto-stops on 900ms silence in toggle mode and sends voice.audio_end", async () => {
    vi.useFakeTimers();
    const { hook, events } = setupHook("idle");

    mockRmsValue = 0.01;
    await act(async () => {
      await hook.result.current.toggle();
    });
    expect(hook.result.current.mode).toBe("toggle");

    // 300ms ambient calibration.
    await act(async () => {
      vi.advanceTimersByTime(300);
    });
    // User speaks.
    mockRmsValue = 0.25;
    await act(async () => {
      vi.advanceTimersByTime(250);
    });
    expect(hook.result.current.mode).toBe("toggle");
    expect(hook.result.current.level).toBeGreaterThan(0);

    // User pauses for 900ms -> silence detector triggers stop().
    mockRmsValue = 0.01;
    await act(async () => {
      vi.advanceTimersByTime(900);
    });
    // Flush stop promise microtasks.
    await act(async () => {
      await Promise.resolve();
    });

    expect(hook.result.current.mode).toBe("idle");
    expect(events[0]).toBe("voice.audio_start");
    expect(events[events.length - 1]).toBe("voice.audio_end");
  });

  it("sets error and supported=false when microphone permission is denied", async () => {
    const denied = new DOMException("Permission denied", "NotAllowedError");
    getUserMediaMock.mockRejectedValueOnce(denied);

    const { hook, sent } = setupHook("idle");
    expect(hook.result.current.supported).toBe(true);

    await act(async () => {
      await hook.result.current.start();
    });

    expect(hook.result.current.supported).toBe(false);
    expect(hook.result.current.error).toMatch(/permission denied/i);
    expect(hook.result.current.mode).toBe("idle");
    expect(sent).toEqual([]);
  });

  it("reports playback start, drain after last=true, and stop on barge-in", async () => {
    const { hook, playbackEvents, emitAudio } = setupHook("idle");

    expect(hook.result.current.playing).toBe(false);

    act(() => {
      emitAudio(makeAudioMsg("turn-a", 0, 2400, { last: false }));
      emitAudio(makeAudioMsg("turn-a", 1, 2400, { last: true }));
    });
    expect(hook.result.current.playing).toBe(true);
    expect(playbackEvents).toEqual(["start"]);

    const ctx = audioContexts[0];
    act(() => {
      ctx.sources[0].finish();
    });
    expect(hook.result.current.playing).toBe(true);
    expect(playbackEvents).toEqual(["start"]);

    act(() => {
      ctx.sources[1].finish();
    });
    expect(hook.result.current.playing).toBe(false);
    expect(playbackEvents).toEqual(["start", "drain"]);

    // Barge-in emits stop immediately.
    act(() => {
      emitAudio(makeAudioMsg("turn-b", 0, 2400, { last: false }));
    });
    expect(hook.result.current.playing).toBe(true);

    await act(async () => {
      await hook.result.current.start();
    });
    expect(hook.result.current.playing).toBe(false);
    expect(playbackEvents).toEqual(["start", "drain", "start", "stop"]);
  });
});

// --- 4. MicButton component tests ---

describe("MicButton", () => {
  function makeVoiceProps(overrides: Partial<UseVoiceResult> = {}): UseVoiceResult {
    return {
      mode: "idle",
      level: 0,
      playing: false,
      start: vi.fn(async () => undefined),
      stop: vi.fn(async () => undefined),
      toggle: vi.fn(async () => undefined),
      supported: true,
      error: null,
      ...overrides,
    };
  }

  it("renders all voice states with distinct aria-label, aria-pressed, and level-scaled ring", () => {
    const base = makeVoiceProps();
    const { rerender, container } = render(<MicButton {...base} voiceState="idle" />);

    const button = screen.getByRole("button");
    expect(button).toHaveAttribute("aria-label", "Hold to talk");
    expect(button).toHaveAttribute("aria-pressed", "false");
    expect(button).not.toBeDisabled();

    // Listening state with level = 0.8 scales the ring via transform.
    rerender(<MicButton {...base} mode="hold" level={0.8} voiceState="listening" />);
    expect(button).toHaveAttribute("aria-label", "Listening — release to send");
    expect(button).toHaveAttribute("aria-pressed", "true");
    const ring = container.querySelector(".stage-mic-ring") as HTMLElement;
    expect(ring.style.transform).toBe("scale(1.360)");

    // Transcribing state.
    rerender(<MicButton {...base} mode="idle" voiceState="transcribing" />);
    expect(button).toHaveAttribute("aria-label", "Transcribing");
    expect(button).toHaveAttribute("aria-busy", "true");
    expect(button).toBeDisabled();

    // Thinking state.
    rerender(<MicButton {...base} mode="idle" voiceState="thinking" />);
    expect(button).toHaveAttribute("aria-label", "Thinking");
    expect(button).toHaveAttribute("aria-busy", "true");
    expect(button).toBeDisabled();

    // Speaking state stays interactive for barge-in.
    rerender(<MicButton {...base} mode="idle" voiceState="speaking" />);
    expect(button).toHaveAttribute("aria-label", "Speaking — tap to interrupt");
    expect(button).toHaveAttribute("aria-pressed", "false");
    expect(button).not.toBeDisabled();

    // Unsupported / permission error state.
    rerender(
      <MicButton
        {...base}
        supported={false}
        error="Microphone permission denied."
        voiceState="idle"
      />,
    );
    expect(button).toHaveAttribute("aria-label", "Microphone unavailable");
    expect(button).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent("Microphone permission denied.");
  });

  it("supports keyboard Space hold-to-talk, Enter toggle, and tapping to barge in while speaking", () => {
    const voice = makeVoiceProps();
    const { rerender } = render(<MicButton {...voice} voiceState="idle" />);
    const button = screen.getByRole("button");

    // Space held -> start("hold"); repeat ignored; Space released -> stop().
    fireEvent.keyDown(button, { key: " ", code: "Space" });
    fireEvent.keyDown(button, { key: " ", code: "Space", repeat: true });
    expect(voice.start).toHaveBeenCalledTimes(1);
    expect(voice.start).toHaveBeenCalledWith("hold");

    fireEvent.keyUp(button, { key: " ", code: "Space" });
    expect(voice.stop).toHaveBeenCalledTimes(1);

    // Enter toggles hands-free.
    fireEvent.keyDown(button, { key: "Enter", code: "Enter" });
    expect(voice.toggle).toHaveBeenCalledTimes(1);

    // Tapping while speaking triggers toggle (which barges in).
    rerender(<MicButton {...voice} voiceState="speaking" />);
    fireEvent.pointerDown(button, { pointerId: 1, button: 0, pointerType: "touch" });
    fireEvent.pointerUp(button, { pointerId: 1, button: 0, pointerType: "touch" });
    expect(voice.toggle).toHaveBeenCalledTimes(2);
  });

  it("distinguishes pointer hold-to-talk from quick tap-to-toggle", () => {
    vi.useFakeTimers();
    const voice = makeVoiceProps();
    render(<MicButton {...voice} voiceState="idle" />);
    const button = screen.getByRole("button");

    // Press and hold past threshold -> hold-to-talk.
    fireEvent.pointerDown(button, { pointerId: 1, button: 0, pointerType: "touch" });
    vi.advanceTimersByTime(250);
    expect(voice.start).toHaveBeenCalledTimes(1);
    expect(voice.start).toHaveBeenCalledWith("hold");
    expect(voice.toggle).not.toHaveBeenCalled();

    fireEvent.pointerUp(button, { pointerId: 1, button: 0, pointerType: "touch" });
    expect(voice.stop).toHaveBeenCalledTimes(1);
    expect(voice.toggle).not.toHaveBeenCalled();
  });
});
