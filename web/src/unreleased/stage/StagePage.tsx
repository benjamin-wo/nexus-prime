import { type ComponentType, type FormEvent, type ReactNode, useCallback, useEffect, useMemo, useState } from "react";

import { Button } from "../../components/ui/Button";
import "./stage.css";
import { type TemplateProps, TEMPLATES } from "./templates";
import type { ActionKind, StageScreen, StageSummary, TemplateId, VoiceState } from "./types";
import { type StageSocket, useStageSocket, type WebSocketConstructor } from "./useStageSocket";
import { StageMic } from "./voice/StageMic";
import type { AudioPlaybackEvent } from "./voice/useVoice";

export interface MicSlotProps {
  voiceState: VoiceState;
  connected: boolean;
  send: StageSocket["send"];
  sendBinary: StageSocket["sendBinary"];
  subscribeAudio: StageSocket["subscribeAudio"];
  onAudioPlayback?: (event: AudioPlaybackEvent) => void;
}

export interface StagePageProps {
  /** Slot for the microphone button that the voice hook fills in later. */
  renderMic?: (props: MicSlotProps) => ReactNode;
  /** Optional injectable WebSocket constructor (used by tests). */
  WebSocketImpl?: WebSocketConstructor;
}

const VOICE_STATE_LABEL: Record<VoiceState, string> = {
  idle: "Ready",
  listening: "Listening",
  transcribing: "Transcribing",
  thinking: "Thinking",
  speaking: "Speaking",
};

function voiceBadgeFor(index: number): string {
  const code = 65 + (index % 26);
  return `#${String.fromCharCode(code)}`;
}

function ActiveTemplate({
  screen,
  targeted,
  changed,
  onAction,
}: {
  screen: StageScreen;
  targeted: ReadonlySet<string>;
  changed: ReadonlySet<string>;
  onAction: TemplateProps<TemplateId>["onAction"];
}) {
  const Component = TEMPLATES[screen.template] as ComponentType<TemplateProps<TemplateId>>;
  return <Component screen={screen} targeted={targeted} changed={changed} onAction={onAction} />;
}

export function StagePage({ renderMic, WebSocketImpl }: StagePageProps) {
  const { state, send, sendBinary, subscribeAudio, setStackOpen, clearError, notifyAudioPlayback } = useStageSocket({
    WebSocketImpl,
  });

  const [draft, setDraft] = useState("");
  const [keyboardOpen, setKeyboardOpen] = useState(false);

  // Close the collapsed keyboard drawer if we return to empty state (where the input is inline).
  useEffect(() => {
    if (!state.active) setKeyboardOpen(false);
  }, [state.active]);

  const handleTemplateAction = useCallback(
    (action: { action: ActionKind; anchor?: string | null; payload?: Record<string, unknown> }) => {
      if (!state.active) return;
      send({
        type: "stage.action",
        screen_id: state.active.screen_id,
        action: action.action,
        ...(action.anchor !== undefined ? { anchor: action.anchor } : {}),
        ...(action.payload !== undefined ? { payload: action.payload } : {}),
      });
    },
    [send, state.active],
  );

  const handleRecall = useCallback(
    (item: StageSummary) => {
      send({
        type: "stage.action",
        screen_id: state.active?.screen_id ?? item.screen_id,
        action: "recall",
        payload: { target_screen_id: item.screen_id },
      });
    },
    [send, state.active],
  );

  const handleUndo = useCallback(() => {
    send({
      type: "stage.action",
      screen_id: state.active?.screen_id ?? "",
      action: "undo",
    });
  }, [send, state.active]);

  const handleOverlayDecision = useCallback(
    (decision: "confirm" | "cancel") => {
      if (!state.overlay) return;
      send({
        type: "stage.action",
        screen_id: state.active?.screen_id ?? "",
        action: decision,
        payload: { overlay_id: state.overlay.overlay_id },
      });
    },
    [send, state.active, state.overlay],
  );

  const handleTextSubmit = useCallback(
    (e: FormEvent) => {
      e.preventDefault();
      const text = draft.trim();
      if (!text) return;
      send({ type: "voice.text", text });
      setDraft("");
      setKeyboardOpen(false);
    },
    [draft, send],
  );

  const sortedRecent = useMemo(
    () => [...state.recent].sort((a, b) => Number(b.pinned) - Number(a.pinned)),
    [state.recent],
  );

  const lastTranscript = state.transcript.length > 0 ? state.transcript[state.transcript.length - 1] : null;

  const transitionClass =
    state.transition === "push"
      ? "stage-screen stage-screen--push"
      : state.transition === "recall"
        ? "stage-screen stage-screen--recall"
        : "stage-screen";

  const micSlot = renderMic ? (
    renderMic({
      voiceState: state.voice.state,
      connected: state.connected,
      send,
      sendBinary,
      subscribeAudio,
      onAudioPlayback: notifyAudioPlayback,
    })
  ) : (
    <StageMic
      voiceState={state.voice.state}
      connected={state.connected}
      send={send}
      sendBinary={sendBinary}
      subscribeAudio={subscribeAudio}
      onAudioPlayback={notifyAudioPlayback}
    />
  );

  const pageClass =
    sortedRecent.length > 0
      ? state.stackOpen
        ? "stage-page stage-page--has-rail stage-page--rail-open"
        : "stage-page stage-page--has-rail"
      : "stage-page";

  return (
    <div className={pageClass}>
      {!state.connected && (
        <div className="stage-banner stage-banner--warning" role="status">
          Connection lost — reconnecting…
        </div>
      )}

      {state.error && (
        <div className="stage-banner stage-banner--error" role="alert">
          <span>{state.error}</span>
          <Button variant="text" size="xs" onClick={clearError}>
            Dismiss
          </Button>
        </div>
      )}

      {state.crumbs.length > 0 && (
        <nav className="stage-crumbs" aria-label="Breadcrumb">
          {state.crumbs.map((crumb, index) => {
            const isLast = index === state.crumbs.length - 1;
            return (
              <span key={`${crumb}-${index}`} className={isLast ? "stage-crumb stage-crumb--current" : "stage-crumb"}>
                {index > 0 && (
                  <span className="stage-crumb-sep" aria-hidden="true">
                    {" › "}
                  </span>
                )}
                <span aria-current={isLast ? "page" : undefined}>{crumb}</span>
              </span>
            );
          })}
        </nav>
      )}

      <main className="stage-main">
        {state.active ? (
          <div
            key={state.active.screen_id}
            className={transitionClass}
            data-transition={state.transition ?? "none"}
          >
            <ActiveTemplate
              screen={state.active}
              targeted={state.targeted}
              changed={state.changed}
              onAction={handleTemplateAction}
            />
          </div>
        ) : (
          <section className="stage-empty" aria-label="Listening">
            <p className="stage-empty-prompt">Say “Plan 4 days in Kyoto…”</p>
            <p className="stage-empty-hint">Talk or type below to start co-planning.</p>
            <form className="stage-text-form" onSubmit={handleTextSubmit}>
              <input
                type="text"
                className="stage-text-input"
                aria-label="Message Nexus"
                placeholder="Plan 4 days in Kyoto…"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
              />
              <Button variant="primary" type="submit">
                Send
              </Button>
            </form>
          </section>
        )}
      </main>

      <div className="stage-dock">
        {(state.navEcho || state.undo) && (
          <div className="stage-floating-row">
            {state.navEcho && (
              <div className="stage-nav-echo" role="status" aria-live="polite">
                {state.navEcho}
              </div>
            )}
            {state.undo && (
              <div className="stage-undo-chip" role="status">
                <span>Updated</span>
                <Button variant="secondary" size="sm" onClick={handleUndo}>
                  Undo
                </Button>
              </div>
            )}
          </div>
        )}

        {state.active && keyboardOpen && (
          <div className="stage-kbd-drawer">
            <form className="stage-text-form" onSubmit={handleTextSubmit}>
              <input
                type="text"
                className="stage-text-input"
                aria-label="Message Nexus"
                placeholder="Type what you want to change…"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                autoFocus
              />
              <Button variant="primary" size="sm" type="submit">
                Send
              </Button>
            </form>
          </div>
        )}

        <div className="stage-voice-pill" data-voice-state={state.voice.state} role="status" aria-live="polite">
          {micSlot}
          <div className="stage-voice-meta">
            <div className="stage-voice-status-line">
              <span className="stage-voice-dot" aria-hidden="true" />
              <span>{VOICE_STATE_LABEL[state.voice.state]}</span>
              {state.voice.pill && <span className="stage-voice-pill-text">· {state.voice.pill}</span>}
            </div>
            {lastTranscript && <div className="stage-voice-transcript">{lastTranscript.text}</div>}
          </div>
          {state.active && (
            <Button
              variant="text"
              size="sm"
              aria-label="Toggle keyboard input"
              aria-expanded={keyboardOpen}
              onClick={() => setKeyboardOpen((open) => !open)}
            >
              {keyboardOpen ? "Hide" : "Type"}
            </Button>
          )}
        </div>

        {sortedRecent.length > 0 && (
          <section
            className={state.stackOpen ? "stage-rail stage-rail--open" : "stage-rail"}
            aria-label="Recent screens"
          >
            <div className="stage-rail-head">
              <button
                type="button"
                className="stage-rail-toggle"
                aria-expanded={state.stackOpen}
                onClick={() => setStackOpen(!state.stackOpen)}
              >
                <span>Recent screens ({sortedRecent.length})</span>
                <span aria-hidden="true">{state.stackOpen ? "▾" : "▴"}</span>
              </button>
            </div>
            <div className="stage-rail-cards">
              {sortedRecent.map((item, idx) => (
                <button
                  key={item.screen_id}
                  type="button"
                  className="stage-recent-card"
                  onClick={() => handleRecall(item)}
                >
                  <div className="stage-recent-meta">
                    {state.stackOpen && <span className="stage-recent-badge">{voiceBadgeFor(idx)}</span>}
                    <span>{item.crumb}</span>
                    {item.pinned && <span className="stage-recent-pin">Pinned</span>}
                  </div>
                  <span className="stage-recent-title">{item.title}</span>
                </button>
              ))}
            </div>
          </section>
        )}
      </div>

      {state.overlay && state.overlay.open && (
        <div
          className="stage-overlay-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) handleOverlayDecision("cancel");
          }}
        >
          <div
            className="stage-overlay-sheet"
            role="dialog"
            aria-modal="true"
            aria-labelledby="stage-overlay-title"
          >
            <h2 id="stage-overlay-title" className="stage-overlay-title">
              {state.overlay.title}
            </h2>
            <p className="stage-overlay-summary">{state.overlay.summary}</p>
            {state.overlay.lines.length > 0 && (
              <ul className="stage-overlay-lines">
                {state.overlay.lines.map((line, i) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            )}
            <div className="stage-overlay-actions">
              <Button variant="primary" onClick={() => handleOverlayDecision("confirm")}>
                {state.overlay.confirm_label || "Confirm"}
              </Button>
              <Button variant="secondary" onClick={() => handleOverlayDecision("cancel")}>
                Cancel
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
