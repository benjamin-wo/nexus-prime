// The browser side of a spoken turn, with no UI of its own: one button's worth of state.
//
//   idle → listening → sending → working → speaking → idle
//
// Tap in idle: record. Tap in listening: stop and send the recording to POST /api/chat/talk. The stream
// says `heard` (the transcript) as soon as speech to text is done (sending → working), then the usual
// steps, views and replies. The reply is spoken a sentence at a time (speaking), unless muted. Tap in
// working or speaking: the person interrupts, so playback stops and the turn is asked to end
// (POST /api/chat/stop); a reply that still arrives is shown, never spoken.

import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, type Reply } from "../api";
import { StreamInterrupted, streamTalk, type ConfirmEvent, type ViewCloseEvent } from "../chatStream";
import type { ViewEvent } from "../panels/types";
import { NO_MIC_HINT, useVoiceRecorder, type Recorded } from "../useVoiceRecorder";
import { SpeechQueue } from "./speechQueue";

export type TalkState = "idle" | "listening" | "sending" | "working" | "speaking";

export const NOTHING_HEARD = "Didn't catch anything. Try again.";
export const CUT_OFF = "The reply was cut off. It will be in the chat.";
export const FAILED = "Something went wrong. Try again.";

export type TalkOptions = {
  /** Spoken replies are off: the loop goes back to idle when the reply arrives. */
  muted?: boolean;
  /** A view to show (`view.show`). */
  onView?: (view: ViewEvent) => void;
  /** A view to take away (`view.close`). */
  onViewClose?: (close: ViewCloseEvent) => void;
  /** A write waiting for the person's yes (`confirm`). */
  onConfirm?: (confirm: ConfirmEvent) => void;
  /** The turn's replies, as POST /api/chat gives them (buttons included). */
  onReplies?: (replies: Reply[]) => void;
  /** For tests: the queue that speaks replies. */
  queue?: SpeechQueue;
};

export type Talk = {
  state: TalkState;
  /** What speech to text made of the recording; null until it is back. */
  heard: string | null;
  /** The reply's text (several replies one per line); null until it arrives. */
  reply: string | null;
  /** The label of the step Nexus is on while working; null when none is running. */
  step: string | null;
  /** What went wrong, in words to show; null when nothing did. */
  error: string | null;
  /** The person interrupted a turn that is still finishing. */
  stopping: boolean;
  /** Seconds recorded so far, while listening. */
  seconds: number;
  /** The one button: what it does depends on the state (see above). */
  tap: () => void;
  /** Throw a recording away, or silence the reply, without sending anything; back to idle. */
  cancel: () => void;
};

export function useTalk(options: TalkOptions = {}): Talk {
  const [state, setState] = useState<TalkState>("idle");
  const [heard, setHeard] = useState<string | null>(null);
  const [reply, setReply] = useState<string | null>(null);
  const [step, setStep] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [stopping, setStopping] = useState(false);

  const opts = useRef(options);
  opts.current = options;
  const [ownQueue] = useState(() => new SpeechQueue());
  const queue = options.queue ?? ownQueue;
  // The state as of now, for callbacks that outlive a render.
  const now = useRef<TalkState>("idle");
  const interrupted = useRef(false);
  // Each turn's number: a stream or a playback that belongs to an older turn changes nothing.
  const turn = useRef(0);

  const go = useCallback((next: TalkState) => {
    now.current = next;
    setState(next);
  }, []);

  const send = useCallback(
    async ({ blob, filename }: Recorded) => {
      const mine = ++turn.current;
      const current = () => turn.current === mine;
      go("sending");
      let replies: Reply[];
      try {
        replies = await streamTalk(blob, filename, {
          onHeard: ({ text }) => {
            if (!current()) return;
            setHeard(text);
            if (now.current === "sending") go("working");
          },
          onStep: ({ label, state: stepState }) => {
            if (current()) setStep(stepState === "running" ? label : null);
          },
          onPanel: (view) => {
            if (current()) opts.current.onView?.(view);
          },
          onViewClose: (close) => {
            if (current()) opts.current.onViewClose?.(close);
          },
          onConfirm: (confirm) => {
            if (current()) opts.current.onConfirm?.(confirm);
          },
        });
      } catch (e) {
        if (!current()) return;
        setStep(null);
        setStopping(false);
        setError(e instanceof StreamInterrupted ? CUT_OFF : e instanceof ApiError ? e.message || FAILED : FAILED);
        go("idle");
        return;
      }
      if (!current()) return;
      setStep(null);
      if (now.current === "sending") go("working"); // a stream with no `heard`
      const text = replies.map((r) => r.text.trim()).filter(Boolean).join("\n");
      setReply(text || null);
      opts.current.onReplies?.(replies);
      const quiet = interrupted.current || opts.current.muted || !text;
      interrupted.current = false;
      setStopping(false);
      if (quiet) {
        go("idle");
        return;
      }
      go("speaking");
      await queue.speak(text);
      if (current() && now.current === "speaking") go("idle");
    },
    [go, queue],
  );

  const recorder = useVoiceRecorder({
    onDone: (recorded) => void send(recorded),
    onUnavailable: () => {
      setError(NO_MIC_HINT);
      go("idle");
    },
    onEmpty: () => {
      setError(NOTHING_HEARD);
      go("idle");
    },
  });

  const interrupt = useCallback(() => {
    queue.stop();
    void api("/chat/stop", { method: "POST" }).catch(() => undefined);
  }, [queue]);

  const tap = useCallback(() => {
    switch (now.current) {
      case "idle":
        setHeard(null);
        setReply(null);
        setStep(null);
        setError(null);
        interrupted.current = false;
        go("listening");
        void recorder.start();
        return;
      case "listening":
        // Still waiting for the mic (the permission prompt is open): nothing to send yet.
        if (recorder.recording) recorder.stop();
        else {
          recorder.cancel();
          go("idle");
        }
        return;
      case "sending":
      case "working":
        // The turn ends at its next step; its reply is shown when it comes, but not spoken.
        interrupted.current = true;
        setStopping(true);
        interrupt();
        return;
      case "speaking":
        interrupt();
        go("idle");
        return;
    }
  }, [go, interrupt, recorder]);

  const cancel = useCallback(() => {
    if (now.current === "listening") recorder.cancel();
    if (now.current === "sending" || now.current === "working") {
      // Nothing more of this turn will be shown; it finishes on the server and is in the chat.
      turn.current++;
      setStep(null);
      setStopping(false);
    }
    queue.stop();
    go("idle");
  }, [go, queue, recorder]);

  // Muting while a reply is spoken silences it at once.
  useEffect(() => {
    if (options.muted && now.current === "speaking") {
      queue.stop();
      go("idle");
    }
  }, [options.muted, go, queue]);

  // Leaving the page silences the reply and forgets the turn.
  useEffect(
    () => () => {
      turn.current++;
      queue.stop();
    },
    [queue],
  );

  return { state, heard, reply, step, error, stopping, seconds: recorder.seconds, tap, cancel };
}
