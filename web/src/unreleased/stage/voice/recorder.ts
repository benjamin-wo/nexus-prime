export const PREFERRED_MIME_TYPES = [
  "audio/webm;codecs=opus",
  "audio/ogg;codecs=opus",
  "audio/mp4",
] as const;

export const DEFAULT_TIMESLICE_MS = 250;
export const DEFAULT_METER_INTERVAL_MS = 50;
export const DEFAULT_CALIBRATION_MS = 300;
export const DEFAULT_SILENCE_MS = 900;

const MIN_SPEECH_RMS = 0.02;
const MAX_SPEECH_RMS = 0.5;

export interface MicRecorderOptions {
  /** Called every ~50 ms with a normalized energy level in [0, 1]. */
  onLevel?: (level: number) => void;
  /** Called once after sustained silence (default 900 ms) following detected speech. */
  onSilence?: () => void;
  /** Called with the chosen MIME type right before chunks are delivered. */
  onStart?: (mime: string) => void;
  timesliceMs?: number;
  meterIntervalMs?: number;
  calibrationMs?: number;
  silenceMs?: number;
}

export function isMicSupported(): boolean {
  return (
    typeof navigator !== "undefined" &&
    typeof navigator.mediaDevices?.getUserMedia === "function" &&
    typeof MediaRecorder !== "undefined"
  );
}

export function pickSupportedMime(): string {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return "";
  }
  for (const candidate of PREFERRED_MIME_TYPES) {
    if (MediaRecorder.isTypeSupported(candidate)) return candidate;
  }
  return "";
}

function getAudioContextCtor(): typeof AudioContext | undefined {
  const g = globalThis as typeof globalThis & { webkitAudioContext?: typeof AudioContext };
  return g.AudioContext ?? g.webkitAudioContext;
}

/**
 * Streams microphone audio via MediaRecorder (250 ms timeslice) alongside an
 * AnalyserNode RMS energy meter and adaptive-threshold silence detector.
 */
export class MicRecorder {
  private readonly defaults: MicRecorderOptions;
  private recorder: MediaRecorder | null = null;
  private stream: MediaStream | null = null;
  private meterCtx: AudioContext | null = null;
  private meterTimer: ReturnType<typeof setInterval> | null = null;
  private stopPromise: Promise<void> | null = null;
  private resolveStop: (() => void) | null = null;
  private starting = false;
  private abortedDuringStart = false;
  private _mime = "";

  constructor(options: MicRecorderOptions = {}) {
    this.defaults = options;
  }

  static isSupported(): boolean {
    return isMicSupported();
  }

  get mime(): string {
    return this._mime;
  }

  get recording(): boolean {
    return this.recorder !== null;
  }

  async start(
    onChunk: (blob: Blob) => void,
    overrides: Partial<MicRecorderOptions> = {},
  ): Promise<void> {
    if (this.recorder || this.starting) return;
    if (!isMicSupported()) {
      throw new Error("Microphone recording is not supported in this browser.");
    }

    const opts: MicRecorderOptions = { ...this.defaults, ...overrides };
    const timesliceMs = opts.timesliceMs ?? DEFAULT_TIMESLICE_MS;

    this.starting = true;
    this.abortedDuringStart = false;

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
        },
      });
    } catch (err) {
      this.starting = false;
      throw err;
    }

    if (this.abortedDuringStart) {
      this.starting = false;
      this.abortedDuringStart = false;
      stream.getTracks().forEach((t) => t.stop());
      return;
    }

    const chosenMime = pickSupportedMime();
    let mediaRecorder: MediaRecorder;
    try {
      mediaRecorder = chosenMime
        ? new MediaRecorder(stream, { mimeType: chosenMime })
        : new MediaRecorder(stream);
    } catch (err) {
      this.starting = false;
      stream.getTracks().forEach((t) => t.stop());
      throw err;
    }

    this._mime = mediaRecorder.mimeType || chosenMime || "audio/webm";
    this.stream = stream;
    this.recorder = mediaRecorder;

    // Buffer any synchronous chunk emitted during mediaRecorder.start() so onStart always runs first.
    let startingSync = true;
    const earlyChunks: Blob[] = [];

    mediaRecorder.ondataavailable = (event: BlobEvent) => {
      if (!event.data || event.data.size === 0) return;
      if (startingSync) {
        earlyChunks.push(event.data);
      } else {
        onChunk(event.data);
      }
    };

    mediaRecorder.onstop = () => {
      this.cleanup();
      const finish = this.resolveStop;
      this.resolveStop = null;
      this.stopPromise = null;
      finish?.();
    };

    mediaRecorder.onerror = () => {
      this.cleanup();
      const finish = this.resolveStop;
      this.resolveStop = null;
      this.stopPromise = null;
      finish?.();
    };

    try {
      mediaRecorder.start(timesliceMs);
    } catch (err) {
      this.starting = false;
      this.cleanup();
      throw err;
    }

    startingSync = false;
    this.starting = false;

    opts.onStart?.(this._mime);
    for (const chunk of earlyChunks) {
      onChunk(chunk);
    }

    this.startMeter(stream, opts);
  }

  /** Stop recording and resolve after the final chunk has been emitted. */
  stop(): Promise<void> {
    if (this.starting && !this.recorder) {
      this.abortedDuringStart = true;
      return Promise.resolve();
    }
    if (this.stopPromise) return this.stopPromise;
    const active = this.recorder;
    if (!active) return Promise.resolve();

    this.stopMeter();

    if (active.state === "inactive") {
      this.cleanup();
      return Promise.resolve();
    }

    this.stopPromise = new Promise<void>((resolve) => {
      this.resolveStop = resolve;
      try {
        active.stop();
      } catch {
        this.cleanup();
        this.resolveStop = null;
        this.stopPromise = null;
        resolve();
      }
    });
    return this.stopPromise;
  }

  private startMeter(stream: MediaStream, opts: MicRecorderOptions): void {
    const AudioCtx = getAudioContextCtor();
    if (!AudioCtx) return;

    let ctx: AudioContext;
    let analyser: AnalyserNode;
    try {
      ctx = new AudioCtx();
      if (
        typeof ctx.createMediaStreamSource !== "function" ||
        typeof ctx.createAnalyser !== "function"
      ) {
        if (typeof ctx.close === "function") void ctx.close().catch(() => undefined);
        return;
      }
      const source = ctx.createMediaStreamSource(stream);
      analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
    } catch {
      return;
    }

    this.meterCtx = ctx;
    const sampleIntervalMs = opts.meterIntervalMs ?? DEFAULT_METER_INTERVAL_MS;
    const calibrationMs = opts.calibrationMs ?? DEFAULT_CALIBRATION_MS;
    const silenceTargetMs = opts.silenceMs ?? DEFAULT_SILENCE_MS;

    const fftSize = analyser.fftSize || 256;
    const floatBuf = new Float32Array(fftSize);
    const byteBuf = new Uint8Array(fftSize);

    let elapsedMs = 0;
    let ambientSum = 0;
    let ambientCount = 0;
    let calibrated = false;
    let threshold = MIN_SPEECH_RMS;
    let speechDetected = false;
    let silentMs = 0;
    let silenceFired = false;

    const readRms = (): number => {
      if (typeof analyser.getFloatTimeDomainData === "function") {
        analyser.getFloatTimeDomainData(floatBuf);
        let sumSq = 0;
        for (let i = 0; i < floatBuf.length; i++) {
          const v = floatBuf[i];
          sumSq += v * v;
        }
        return Math.sqrt(sumSq / floatBuf.length);
      }
      if (typeof analyser.getByteTimeDomainData === "function") {
        analyser.getByteTimeDomainData(byteBuf);
        let sumSq = 0;
        for (let i = 0; i < byteBuf.length; i++) {
          const v = (byteBuf[i] - 128) / 128;
          sumSq += v * v;
        }
        return Math.sqrt(sumSq / byteBuf.length);
      }
      return 0;
    };

    this.meterTimer = setInterval(() => {
      const rms = readRms();
      const level = Math.min(1, Math.max(0, rms * 3));
      opts.onLevel?.(level);

      elapsedMs += sampleIntervalMs;
      if (!calibrated) {
        ambientSum += rms;
        ambientCount += 1;
        if (elapsedMs >= calibrationMs) {
          const ambientAvg = ambientCount > 0 ? ambientSum / ambientCount : 0;
          threshold = Math.min(
            MAX_SPEECH_RMS,
            Math.max(MIN_SPEECH_RMS, ambientAvg * 2.2 + 0.01),
          );
          calibrated = true;
        }
        return;
      }

      if (rms >= threshold) {
        speechDetected = true;
        silentMs = 0;
      } else if (speechDetected && !silenceFired) {
        silentMs += sampleIntervalMs;
        if (silentMs >= silenceTargetMs) {
          silenceFired = true;
          opts.onSilence?.();
        }
      }
    }, sampleIntervalMs);
  }

  private stopMeter(): void {
    if (this.meterTimer !== null) {
      clearInterval(this.meterTimer);
      this.meterTimer = null;
    }
    if (this.meterCtx) {
      const ctx = this.meterCtx;
      this.meterCtx = null;
      if (typeof ctx.close === "function" && ctx.state !== "closed") {
        void ctx.close().catch(() => undefined);
      }
    }
  }

  private cleanup(): void {
    this.stopMeter();
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.recorder = null;
  }
}
