import {
  useEffect,
  useRef,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
} from "react";
import { Icon } from "../../../components/Icon";
import type { VoiceState } from "../types";
import type { UseVoiceResult } from "./useVoice";
import "./micButton.css";

export interface MicButtonProps extends UseVoiceResult {
  voiceState: VoiceState;
  className?: string;
}

export type MicVisualState = VoiceState | "unsupported";

const HOLD_THRESHOLD_MS = 220;

function resolveVisualState(
  supported: boolean,
  mode: UseVoiceResult["mode"],
  voiceState: VoiceState,
): MicVisualState {
  if (!supported) return "unsupported";
  if (mode !== "idle") return "listening";
  return voiceState;
}

function labelForState(state: MicVisualState, mode: UseVoiceResult["mode"]): string {
  switch (state) {
    case "unsupported":
      return "Microphone unavailable";
    case "listening":
      return mode === "toggle" ? "Listening — tap to stop" : "Listening — release to send";
    case "transcribing":
      return "Transcribing";
    case "thinking":
      return "Thinking";
    case "speaking":
      return "Speaking — tap to interrupt";
    case "idle":
    default:
      return "Hold to talk";
  }
}

function captionForState(
  state: MicVisualState,
  mode: UseVoiceResult["mode"],
  error: string | null,
): string {
  if (error) return error;
  switch (state) {
    case "unsupported":
      return "Mic unavailable";
    case "listening":
      return mode === "toggle" ? "Tap to stop" : "Release to send";
    case "transcribing":
      return "Transcribing…";
    case "thinking":
      return "Thinking…";
    case "speaking":
      return "Tap to interrupt";
    case "idle":
    default:
      return "Hold or tap";
  }
}

/**
 * Primary round microphone control for the bottom of the Stage.
 * Supports hold-to-talk (pointer hold or Space held), tap-to-toggle (quick tap
 * or Enter), and barge-in (tap/hold while the agent is speaking).
 */
export function MicButton({
  mode,
  level,
  start,
  stop,
  toggle,
  supported,
  error,
  voiceState,
  className,
}: MicButtonProps) {
  const holdTimerRef = useRef<number | null>(null);
  const pointerActiveRef = useRef(false);
  const heldRef = useRef(false);
  const pointerHandledClickRef = useRef(false);
  const spaceHeldRef = useRef(false);

  const visualState = resolveVisualState(supported, mode, voiceState);
  const busy = visualState === "transcribing" || visualState === "thinking";
  const disabled = !supported || busy;
  const listening = visualState === "listening";

  const clearHoldTimer = () => {
    if (holdTimerRef.current !== null) {
      window.clearTimeout(holdTimerRef.current);
      holdTimerRef.current = null;
    }
  };

  useEffect(() => {
    return () => {
      clearHoldTimer();
    };
  }, []);

  const handlePointerDown = (e: PointerEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (e.pointerType === "mouse" && e.button !== 0) return;

    pointerActiveRef.current = true;
    pointerHandledClickRef.current = true;
    heldRef.current = false;

    try {
      e.currentTarget.setPointerCapture?.(e.pointerId);
    } catch {
      // Synthetic events or unsupported environments may reject pointer capture.
    }

    if (mode === "idle") {
      clearHoldTimer();
      holdTimerRef.current = window.setTimeout(() => {
        holdTimerRef.current = null;
        if (!pointerActiveRef.current) return;
        heldRef.current = true;
        void start("hold");
      }, HOLD_THRESHOLD_MS);
    }
  };

  const handlePointerUp = () => {
    if (!pointerActiveRef.current) return;
    pointerActiveRef.current = false;
    clearHoldTimer();

    if (heldRef.current) {
      heldRef.current = false;
      void stop();
    } else {
      void toggle();
    }
  };

  const handlePointerCancel = () => {
    clearHoldTimer();
    pointerActiveRef.current = false;
    if (heldRef.current) {
      heldRef.current = false;
      void stop();
    }
  };

  const handleClick = () => {
    if (pointerHandledClickRef.current) {
      pointerHandledClickRef.current = false;
      return;
    }
    if (disabled) return;
    void toggle();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (e.key === " " || e.code === "Space") {
      e.preventDefault();
      if (e.repeat || spaceHeldRef.current) return;
      spaceHeldRef.current = true;
      void start("hold");
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (e.repeat) return;
      void toggle();
    }
  };

  const handleKeyUp = (e: KeyboardEvent<HTMLButtonElement>) => {
    if ((e.key === " " || e.code === "Space") && spaceHeldRef.current) {
      e.preventDefault();
      spaceHeldRef.current = false;
      void stop();
    }
  };

  const handleBlur = () => {
    if (spaceHeldRef.current) {
      spaceHeldRef.current = false;
      void stop();
    }
  };

  const clampedLevel = Math.min(1, Math.max(0, Number.isFinite(level) ? level : 0));
  const ringScale = listening ? 1 + clampedLevel * 0.45 : 1;
  const ringStyle: CSSProperties = {
    transform: `scale(${ringScale.toFixed(3)})`,
    opacity: listening ? Number((0.35 + clampedLevel * 0.55).toFixed(3)) : 0,
  };

  const ariaLabel = labelForState(visualState, mode);
  const caption = captionForState(visualState, mode, error);

  return (
    <div className={className ? `stage-mic-wrap ${className}` : "stage-mic-wrap"}>
      <div className="stage-mic-stage" data-state={visualState}>
        <span className="stage-mic-ring-outer" aria-hidden="true" />
        <span className="stage-mic-ring" aria-hidden="true" style={ringStyle} />
        <button
          type="button"
          className="stage-mic-control"
          data-state={visualState}
          data-mode={mode}
          aria-label={ariaLabel}
          aria-pressed={listening}
          aria-busy={busy || undefined}
          disabled={disabled}
          onPointerDown={handlePointerDown}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerCancel}
          onClick={handleClick}
          onKeyDown={handleKeyDown}
          onKeyUp={handleKeyUp}
          onBlur={handleBlur}
        >
          {visualState === "listening" && (
            <span className="stage-mic-bars" aria-hidden="true">
              <span />
              <span />
              <span />
              <span />
            </span>
          )}
          {visualState === "speaking" && (
            <span className="stage-mic-bars stage-mic-bars-speaking" aria-hidden="true">
              <span />
              <span />
              <span />
              <span />
            </span>
          )}
          {visualState === "transcribing" && (
            <span className="stage-mic-dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
          )}
          {visualState === "thinking" && (
            <span className="stage-mic-think" aria-hidden="true">
              <svg
                width="22"
                height="22"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                focusable="false"
              >
                <path d="M12 3a9 9 0 0 1 9 9" />
              </svg>
            </span>
          )}
          {(visualState === "idle" || visualState === "unsupported") && (
            <Icon name="mic" size={26} />
          )}
        </button>
      </div>
      <p
        className={error ? "stage-mic-caption stage-mic-caption-error" : "stage-mic-caption"}
        role={error ? "alert" : "status"}
        aria-live="polite"
      >
        {caption}
      </p>
    </div>
  );
}
