import { useCallback, useEffect, useRef, useState } from "react";
import type { ClientMessage, VoiceState } from "../types";
import { PcmPlayer, type VoiceAudioMessage } from "./pcmPlayer";
import { isMicSupported, MicRecorder } from "./recorder";

export type VoiceMode = "idle" | "hold" | "toggle";
export type AudioPlaybackEvent = "start" | "drain" | "stop";

export interface UseVoiceParams {
  send: (msg: ClientMessage) => void;
  sendBinary: (data: Blob | ArrayBuffer) => void;
  subscribeAudio: (cb: (msg: VoiceAudioMessage) => void) => () => void;
  voiceState: VoiceState;
  /** Called when client PCM playback starts a turn, drains after `last=true`, or stops on barge-in. */
  onAudioPlayback?: (event: AudioPlaybackEvent) => void;
}

export interface UseVoiceResult {
  mode: VoiceMode;
  level: number;
  playing: boolean;
  start: (inputMode?: "hold" | "toggle") => Promise<void>;
  stop: () => Promise<void>;
  toggle: () => Promise<void>;
  supported: boolean;
  error: string | null;
}

function describeMicError(err: unknown): string {
  const name =
    typeof err === "object" && err !== null && "name" in err
      ? String((err as { name: unknown }).name)
      : "";
  if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") {
    return "Microphone permission denied.";
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return "No microphone found.";
  }
  if (name === "NotReadableError" || name === "TrackStartError") {
    return "Microphone is busy or unavailable.";
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return "Microphone unavailable.";
}

/**
 * Coordinates browser microphone streaming (hold-to-talk & tap-to-toggle with
 * silence auto-stop) and gapless PCM playback with barge-in over the Stage socket.
 */
export function useVoice({
  send,
  sendBinary,
  subscribeAudio,
  voiceState,
  onAudioPlayback,
}: UseVoiceParams): UseVoiceResult {
  const [mode, setMode] = useState<VoiceMode>("idle");
  const [level, setLevel] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [supported, setSupported] = useState<boolean>(() => isMicSupported());
  const [error, setError] = useState<string | null>(null);

  const sendRef = useRef(send);
  sendRef.current = send;
  const sendBinaryRef = useRef(sendBinary);
  sendBinaryRef.current = sendBinary;
  const voiceStateRef = useRef(voiceState);
  voiceStateRef.current = voiceState;
  const onAudioPlaybackRef = useRef(onAudioPlayback);
  onAudioPlaybackRef.current = onAudioPlayback;

  const playerRef = useRef<PcmPlayer | null>(null);
  const recorderRef = useRef<MicRecorder | null>(null);

  const modeRef = useRef<VoiceMode>("idle");
  const startingRef = useRef(false);
  const recordingRef = useRef(false);
  const stoppingRef = useRef(false);
  const audioStartedRef = useRef(false);
  const pendingStopRef = useRef(false);
  const unmountedRef = useRef(false);

  const getPlayer = useCallback((): PcmPlayer => {
    if (!playerRef.current) {
      playerRef.current = new PcmPlayer({
        onStart: () => {
          if (!unmountedRef.current) setPlaying(true);
          onAudioPlaybackRef.current?.("start");
        },
        onDrain: () => {
          if (!unmountedRef.current) setPlaying(false);
          onAudioPlaybackRef.current?.("drain");
        },
      });
    }
    return playerRef.current;
  }, []);

  const getRecorder = useCallback((): MicRecorder => {
    if (!recorderRef.current) {
      recorderRef.current = new MicRecorder();
    }
    return recorderRef.current;
  }, []);

  useEffect(() => {
    const player = getPlayer();
    return subscribeAudio((msg) => {
      player.enqueue(msg);
    });
  }, [getPlayer, subscribeAudio]);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
      void recorderRef.current?.stop();
      playerRef.current?.dispose();
      playerRef.current = null;
    };
  }, []);

  const stop = useCallback(async (): Promise<void> => {
    if (startingRef.current && !recordingRef.current) {
      pendingStopRef.current = true;
      await getRecorder().stop();
      startingRef.current = false;
      return;
    }
    if (!recordingRef.current || stoppingRef.current) return;

    stoppingRef.current = true;
    try {
      await getRecorder().stop();
    } finally {
      const shouldSendEnd = audioStartedRef.current;
      audioStartedRef.current = false;
      recordingRef.current = false;
      stoppingRef.current = false;
      modeRef.current = "idle";
      if (shouldSendEnd) {
        sendRef.current({ type: "voice.audio_end" });
      }
      if (!unmountedRef.current) {
        setMode("idle");
        setLevel(0);
      }
    }
  }, [getRecorder]);

  const stopRef = useRef(stop);
  stopRef.current = stop;

  const start = useCallback(
    async (inputMode: "hold" | "toggle" = "hold"): Promise<void> => {
      const player = getPlayer();
      player.unlock();

      if (startingRef.current || recordingRef.current) return;

      if (!isMicSupported()) {
        if (!unmountedRef.current) {
          setSupported(false);
          setError("Microphone is not supported in this browser.");
        }
        return;
      }

      if (player.isPlaying() || voiceStateRef.current === "speaking") {
        player.stop();
        if (!unmountedRef.current) setPlaying(false);
        onAudioPlaybackRef.current?.("stop");
        sendRef.current({ type: "voice.barge_in" });
      }

      startingRef.current = true;
      pendingStopRef.current = false;
      audioStartedRef.current = false;

      try {
        await getRecorder().start(
          (blob) => {
            sendBinaryRef.current(blob);
          },
          {
            onStart: (mime) => {
              audioStartedRef.current = true;
              recordingRef.current = true;
              modeRef.current = inputMode;
              sendRef.current({ type: "voice.audio_start", mime });
              if (!unmountedRef.current) {
                setMode(inputMode);
                setError(null);
              }
            },
            onLevel: (nextLevel) => {
              if (!unmountedRef.current) setLevel(nextLevel);
            },
            onSilence: () => {
              if (modeRef.current === "toggle") {
                void stopRef.current();
              }
            },
          },
        );
      } catch (err) {
        startingRef.current = false;
        recordingRef.current = false;
        audioStartedRef.current = false;
        modeRef.current = "idle";
        if (!unmountedRef.current) {
          setMode("idle");
          setLevel(0);
          setSupported(false);
          setError(describeMicError(err));
        }
        return;
      }

      startingRef.current = false;
      if (pendingStopRef.current && recordingRef.current) {
        pendingStopRef.current = false;
        await stopRef.current();
      }
    },
    [getPlayer, getRecorder],
  );

  const toggle = useCallback(async (): Promise<void> => {
    if (recordingRef.current || startingRef.current) {
      await stop();
      return;
    }
    await start("toggle");
  }, [start, stop]);

  return { mode, level, playing, start, stop, toggle, supported, error };
}
