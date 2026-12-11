import { useCallback, useEffect, useReducer, useRef } from "react";

import { createInitialStageState, stageReducer, type StageState } from "./stageReducer";
import { type ClientMessage, type ServerMessage, STAGE_WS_PATH } from "./types";
import type { AudioPlaybackEvent } from "./voice/useVoice";

export type VoiceAudioMessage = Extract<ServerMessage, { type: "voice.audio" }>;
export type AudioListener = (msg: VoiceAudioMessage) => void;
export type WebSocketConstructor = new (url: string) => WebSocket;

export interface UseStageSocketOptions {
  /** Injectable WebSocket constructor for tests. */
  WebSocketImpl?: WebSocketConstructor;
  /** Override the WebSocket URL (defaults to current origin + STAGE_WS_PATH). */
  url?: string;
  /** Injectable RNG for deterministic backoff jitter in tests. */
  random?: () => number;
}

export interface StageSocket {
  state: StageState;
  send: (msg: ClientMessage) => void;
  sendBinary: (data: Blob | ArrayBuffer) => void;
  subscribeAudio: (cb: AudioListener) => () => void;
  setStackOpen: (open: boolean) => void;
  clearError: () => void;
  notifyAudioPlayback: (event: AudioPlaybackEvent) => void;
}

export const RECONNECT_BASE_MS = 500;
export const RECONNECT_MAX_MS = 8000;
export const TARGET_CLEAR_MS = 1500;
export const CHANGED_CLEAR_MS = 2000;
export const NAV_ECHO_CLEAR_MS = 1500;
export const UNDO_CLEAR_MS = 5000;

export function stageWsUrl(loc: Pick<Location, "protocol" | "host"> = window.location): string {
  const proto = loc.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${loc.host}${STAGE_WS_PATH}`;
}

export function backoffDelayMs(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(RECONNECT_MAX_MS, RECONNECT_BASE_MS * 2 ** attempt);
  const jitter = 0.75 + random() * 0.5;
  return Math.round(Math.min(RECONNECT_MAX_MS, base * jitter));
}

export function useStageSocket(options: UseStageSocketOptions = {}): StageSocket {
  const { WebSocketImpl, url, random = Math.random } = options;
  const [state, dispatch] = useReducer(stageReducer, undefined, createInitialStageState);

  const wsRef = useRef<WebSocket | null>(null);
  const audioListenersRef = useRef<Set<AudioListener>>(new Set());
  const targetedScreenIdRef = useRef<string | null>(null);
  const randomRef = useRef(random);
  randomRef.current = random;

  const timersRef = useRef<{
    reconnect: ReturnType<typeof setTimeout> | null;
    targeted: ReturnType<typeof setTimeout> | null;
    changed: ReturnType<typeof setTimeout> | null;
    navEcho: ReturnType<typeof setTimeout> | null;
    undo: ReturnType<typeof setTimeout> | null;
  }>({
    reconnect: null,
    targeted: null,
    changed: null,
    navEcho: null,
    undo: null,
  });

  const clearTimer = useCallback((key: keyof typeof timersRef.current) => {
    const id = timersRef.current[key];
    if (id !== null) {
      clearTimeout(id);
      timersRef.current[key] = null;
    }
  }, []);

  const send = useCallback((msg: ClientMessage) => {
    const ws = wsRef.current;
    if (!ws) return;
    const openState = typeof ws.OPEN === "number" ? ws.OPEN : 1;
    if (ws.readyState === openState) {
      ws.send(JSON.stringify(msg));
    }
  }, []);

  const sendBinary = useCallback((data: Blob | ArrayBuffer) => {
    const ws = wsRef.current;
    if (!ws) return;
    const openState = typeof ws.OPEN === "number" ? ws.OPEN : 1;
    if (ws.readyState === openState) {
      ws.send(data);
    }
  }, []);

  const subscribeAudio = useCallback((cb: AudioListener) => {
    audioListenersRef.current.add(cb);
    return () => {
      audioListenersRef.current.delete(cb);
    };
  }, []);

  const setStackOpen = useCallback((open: boolean) => {
    dispatch({ type: "stack.set", open });
  }, []);

  const clearError = useCallback(() => {
    dispatch({ type: "clear.error" });
  }, []);

  const notifyAudioPlayback = useCallback((event: AudioPlaybackEvent) => {
    if (event === "start") dispatch({ type: "voice.audio.start" });
    else if (event === "drain") dispatch({ type: "voice.audio.drain" });
    else dispatch({ type: "voice.audio.stop" });
  }, []);

  useEffect(() => {
    const Ctor = WebSocketImpl ?? globalThis.WebSocket;
    if (!Ctor) return;

    let disposed = false;
    let attempt = 0;

    const connect = () => {
      if (disposed) return;
      const targetUrl = url ?? stageWsUrl();
      const ws = new Ctor(targetUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        if (disposed || wsRef.current !== ws) return;
        attempt = 0;
        dispatch({ type: "ws.open" });
      };

      ws.onmessage = (event: MessageEvent) => {
        if (disposed || wsRef.current !== ws) return;
        if (typeof event.data !== "string") return;
        let msg: ServerMessage;
        try {
          msg = JSON.parse(event.data) as ServerMessage;
        } catch {
          return;
        }
        if (!msg || typeof msg.type !== "string") return;

        if (msg.type === "ping") {
          const openState = typeof ws.OPEN === "number" ? ws.OPEN : 1;
          if (ws.readyState === openState) {
            ws.send(JSON.stringify({ type: "pong" satisfies ClientMessage["type"] }));
          }
          return;
        }

        if (msg.type === "voice.audio") {
          for (const listener of audioListenersRef.current) {
            listener(msg);
          }
          return;
        }

        if (msg.type === "stage.sync") {
          targetedScreenIdRef.current = null;
          clearTimer("targeted");
          clearTimer("changed");
          clearTimer("undo");
        } else if (msg.type === "stage.push") {
          targetedScreenIdRef.current = null;
          clearTimer("targeted");
          clearTimer("changed");
          clearTimer("undo");
        } else if (msg.type === "stage.target") {
          targetedScreenIdRef.current = msg.screen_id;
          clearTimer("targeted");
          timersRef.current.targeted = setTimeout(() => {
            timersRef.current.targeted = null;
            targetedScreenIdRef.current = null;
            dispatch({ type: "clear.targeted" });
          }, TARGET_CLEAR_MS);
        } else if (msg.type === "stage.patch") {
          if (targetedScreenIdRef.current === msg.screen.screen_id) {
            targetedScreenIdRef.current = null;
            clearTimer("targeted");
          }
          clearTimer("changed");
          if (msg.changed_refs.length > 0) {
            timersRef.current.changed = setTimeout(() => {
              timersRef.current.changed = null;
              dispatch({ type: "clear.changed" });
            }, CHANGED_CLEAR_MS);
          }
          clearTimer("undo");
          if (msg.undoable) {
            timersRef.current.undo = setTimeout(() => {
              timersRef.current.undo = null;
              dispatch({ type: "clear.undo" });
            }, UNDO_CLEAR_MS);
          }
        } else if (msg.type === "stage.nav" && msg.echo) {
          clearTimer("navEcho");
          timersRef.current.navEcho = setTimeout(() => {
            timersRef.current.navEcho = null;
            dispatch({ type: "clear.navEcho" });
          }, NAV_ECHO_CLEAR_MS);
        }

        dispatch(msg);
      };

      ws.onclose = () => {
        if (wsRef.current === ws) wsRef.current = null;
        if (disposed) return;
        dispatch({ type: "ws.close" });
        clearTimer("reconnect");
        const delay = backoffDelayMs(attempt, randomRef.current);
        attempt += 1;
        timersRef.current.reconnect = setTimeout(() => {
          timersRef.current.reconnect = null;
          connect();
        }, delay);
      };
    };

    connect();

    return () => {
      disposed = true;
      clearTimer("reconnect");
      clearTimer("targeted");
      clearTimer("changed");
      clearTimer("navEcho");
      clearTimer("undo");
      const ws = wsRef.current;
      wsRef.current = null;
      if (ws) {
        ws.onopen = null;
        ws.onmessage = null;
        ws.onclose = null;
        ws.close();
      }
    };
  }, [WebSocketImpl, url, clearTimer]);

  return { state, send, sendBinary, subscribeAudio, setStackOpen, clearError, notifyAudioPlayback };
}
