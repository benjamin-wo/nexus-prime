import type { ServerMessage } from "../types";

export type VoiceAudioMessage = Extract<ServerMessage, { type: "voice.audio" }>;

export interface PcmPlayerOptions {
  /** Called on the first playable audio frame of a turn. */
  onStart?: (turnId: string) => void;
  /** Called once the last scheduled buffer of a turn finishes playing naturally (after `last=true`). */
  onIdle?: () => void;
  /** Alias for `onIdle`: called once the turn's last chunk (`last=true`) finishes playing. */
  onDrain?: () => void;
}

const IDLE_LEAD_TIME_SEC = 0.05;
const MAX_DROPPED_TURNS = 64;

function getAudioContextCtor(): typeof AudioContext | undefined {
  const g = globalThis as typeof globalThis & { webkitAudioContext?: typeof AudioContext };
  return g.AudioContext ?? g.webkitAudioContext;
}

/** Decode base64 little-endian signed 16-bit mono PCM into normalized Float32 samples in [-1, 1]. */
export function decodePcm16Base64(b64: string): Float32Array<ArrayBuffer> {
  if (!b64) return new Float32Array(new ArrayBuffer(0));
  const binary = atob(b64);
  const byteLength = binary.length;
  const sampleCount = Math.floor(byteLength / 2);
  if (sampleCount === 0) return new Float32Array(new ArrayBuffer(0));

  const bytes = new Uint8Array(sampleCount * 2);
  for (let i = 0; i < bytes.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }

  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const floats = new Float32Array(new ArrayBuffer(sampleCount * 4));
  for (let i = 0; i < sampleCount; i++) {
    floats[i] = view.getInt16(i * 2, true) / 32768;
  }
  return floats;
}

/**
 * Gapless streaming PCM player backed by a single AudioContext.
 *
 * Call `unlock()` on the first user gesture so browsers allow audio playback.
 * Each `voice.audio` frame is scheduled back-to-back at the frame's own
 * `sample_rate` (letting the browser resample if the AudioContext runs at a
 * different rate). Calling `stop()` immediately stops all scheduled sources
 * and marks the active turn as dropped so late frames for it are ignored.
 */
export class PcmPlayer {
  private ctx: AudioContext | null = null;
  private activeSources = new Set<AudioBufferSourceNode>();
  private nextStartTime = 0;
  private currentTurnId: string | null = null;
  private lastChunkReceived = false;
  private turnSpeaking = false;
  private droppedTurns = new Set<string>();
  private generation = 0;
  private onStartCallback?: (turnId: string) => void;
  private onIdleCallback?: () => void;
  private onDrainCallback?: () => void;

  constructor(options: PcmPlayerOptions = {}) {
    this.onStartCallback = options.onStart;
    this.onIdleCallback = options.onIdle;
    this.onDrainCallback = options.onDrain;
  }

  setOnStart(cb: ((turnId: string) => void) | undefined): void {
    this.onStartCallback = cb;
  }

  setOnIdle(cb: (() => void) | undefined): void {
    this.onIdleCallback = cb;
  }

  setOnDrain(cb: (() => void) | undefined): void {
    this.onDrainCallback = cb;
  }

  /** Create or resume the shared AudioContext (call on first user gesture). */
  unlock(): AudioContext | null {
    const ctx = this.ensureContext();
    if (ctx && ctx.state === "suspended" && typeof ctx.resume === "function") {
      void ctx.resume().catch(() => undefined);
    }
    return ctx;
  }

  private ensureContext(): AudioContext | null {
    if (this.ctx) return this.ctx;
    const Ctor = getAudioContextCtor();
    if (!Ctor) return null;
    this.ctx = new Ctor();
    return this.ctx;
  }

  private markTurnDropped(turnId: string): void {
    this.droppedTurns.add(turnId);
    if (this.droppedTurns.size > MAX_DROPPED_TURNS) {
      const oldest = this.droppedTurns.values().next().value;
      if (oldest !== undefined) this.droppedTurns.delete(oldest);
    }
  }

  private stopActiveSources(): void {
    this.generation += 1;
    for (const source of this.activeSources) {
      source.onended = null;
      try {
        source.stop();
      } catch {
        // Already stopped or never started.
      }
      try {
        source.disconnect();
      } catch {
        // Already disconnected.
      }
    }
    this.activeSources.clear();
    this.nextStartTime = 0;
  }

  private finishTurn(): void {
    this.turnSpeaking = false;
    this.currentTurnId = null;
    this.lastChunkReceived = false;
    this.nextStartTime = 0;
    this.onIdleCallback?.();
    this.onDrainCallback?.();
  }

  enqueue(msg: VoiceAudioMessage): void {
    if (this.droppedTurns.has(msg.turn_id)) return;

    if (this.currentTurnId !== null && this.currentTurnId !== msg.turn_id) {
      // A newer turn has started; drop any late frames from the previous turn and stop its sources.
      this.markTurnDropped(this.currentTurnId);
      this.stopActiveSources();
      this.turnSpeaking = false;
      this.lastChunkReceived = false;
    }
    this.currentTurnId = msg.turn_id;

    if (msg.last) {
      this.lastChunkReceived = true;
    }

    const samples = decodePcm16Base64(msg.pcm_b64);
    if (samples.length === 0) {
      if (this.lastChunkReceived && this.activeSources.size === 0) {
        if (this.turnSpeaking) {
          this.finishTurn();
        } else {
          this.currentTurnId = null;
          this.lastChunkReceived = false;
        }
      }
      return;
    }

    const ctx = this.unlock();
    if (!ctx) return;

    const sampleRate = msg.sample_rate > 0 ? msg.sample_rate : 24000;
    const buffer = ctx.createBuffer(1, samples.length, sampleRate);
    if (typeof buffer.copyToChannel === "function") {
      buffer.copyToChannel(samples, 0);
    } else {
      buffer.getChannelData(0).set(samples);
    }

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);

    const idle = this.activeSources.size === 0 || this.nextStartTime < ctx.currentTime;
    const startTime = idle ? ctx.currentTime + IDLE_LEAD_TIME_SEC : this.nextStartTime;
    const duration =
      typeof buffer.duration === "number" && buffer.duration > 0
        ? buffer.duration
        : samples.length / sampleRate;
    this.nextStartTime = startTime + duration;

    const gen = this.generation;
    this.activeSources.add(source);
    source.onended = () => {
      if (this.generation !== gen) return;
      this.activeSources.delete(source);
      if (this.activeSources.size === 0) {
        this.nextStartTime = 0;
        if (this.lastChunkReceived) {
          this.finishTurn();
        }
      }
    };

    source.start(startTime);

    if (!this.turnSpeaking) {
      this.turnSpeaking = true;
      this.onStartCallback?.(msg.turn_id);
    }
  }

  /** Immediately stop all scheduled sources and drop the current turn. */
  stop(): void {
    if (this.currentTurnId !== null) {
      this.markTurnDropped(this.currentTurnId);
      this.currentTurnId = null;
    }
    this.lastChunkReceived = false;
    this.turnSpeaking = false;
    this.stopActiveSources();
  }

  isPlaying(): boolean {
    return this.activeSources.size > 0 || this.turnSpeaking;
  }

  dispose(): void {
    this.stop();
    if (this.ctx) {
      const ctx = this.ctx;
      this.ctx = null;
      if (typeof ctx.close === "function" && ctx.state !== "closed") {
        void ctx.close().catch(() => undefined);
      }
    }
  }
}
