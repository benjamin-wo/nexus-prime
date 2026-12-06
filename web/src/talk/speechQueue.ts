// Speaks a reply aloud, a sentence at a time: each sentence goes to POST /api/speech and the audio plays in
// order. The first sentence is asked for at once and the next while one plays, so speech starts after one
// round trip and has no gaps. A sentence that fails is skipped without a word: the reply is on screen anyway.
// The server only speaks text Nexus said, compared word for word, so stripping markdown and emoji here is safe.

import { csrfHeader } from "../api";

/** The most `POST /api/speech` takes; a longer sentence is cut at a space. */
export const MAX_SENTENCE = 400;

// Abbreviations whose full stop doesn't end a sentence (compared in lower case, with the stop).
const ABBREVIATIONS = new Set([
  "e.g.", "i.e.", "etc.", "vs.", "approx.", "incl.", "excl.", "est.", "no.", "nos.", "mr.", "mrs.", "ms.", "dr.",
  "st.", "jr.", "sr.", "a.m.", "p.m.", "u.s.", "u.k.", "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.",
  "sep.", "sept.", "oct.", "nov.", "dec.", "mon.", "tue.", "wed.", "thu.", "fri.", "sat.", "sun.",
]);

// Emoji and what holds them together: pictographs, skin tones, flags, keycaps, joiners, variation selectors.
const EMOJI = /[\p{Extended_Pictographic}\u{1F3FB}-\u{1F3FF}\u{1F1E6}-\u{1F1FF}⃣‍︎️]/gu;

/** `text` as it should be heard: no markdown, links, code marks or emoji, one paragraph per line. */
export function speakable(text: string): string {
  return text
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1") // [label](url) and images: the label
    .replace(/`+/g, "")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "") // headings
    .replace(/^\s*>\s?/gm, "") // quotes
    .replace(/^\s*(?:[-*+•]|\d+[.)])\s+/gm, "") // list bullets and numbers
    .replace(/\*+|(?<![\p{L}\p{N}])_+|_+(?![\p{L}\p{N}])/gu, "") // emphasis, but not snake_case
    .replace(/~~/g, "")
    .replace(/\|/g, " ")
    .replace(EMOJI, "")
    .split(/\r?\n/)
    .map((line) => line.replace(/\s+/g, " ").trim())
    .filter((line) => /[\p{L}\p{N}]/u.test(line))
    .join("\n");
}

/** Whether the stop at `end` (the index just past `.`, `!`, `?` or `…`) ends a sentence in `line`. */
function endsSentence(line: string, end: number): boolean {
  const rest = line.slice(end);
  if (rest === "") return true;
  if (!/^\s/.test(rest)) return false; // 1,412.50 or e.g.x: no space, no end
  const next = rest.trimStart()[0] ?? "";
  if (/\p{Ll}/u.test(next)) return false; // "… and then", "e.g. the": the sentence goes on
  const word = line.slice(0, end).split(/\s/).pop()?.toLowerCase() ?? "";
  return !ABBREVIATIONS.has(word.replace(/^[("'“‘]+/, ""));
}

/** Cut a sentence longer than `MAX_SENTENCE` at spaces. */
function chunks(sentence: string): string[] {
  const out: string[] = [];
  let rest = sentence;
  while (rest.length > MAX_SENTENCE) {
    const space = rest.lastIndexOf(" ", MAX_SENTENCE);
    const at = space > 0 ? space : MAX_SENTENCE;
    out.push(rest.slice(0, at).trim());
    rest = rest.slice(at).trim();
  }
  if (rest) out.push(rest);
  return out;
}

/** The reply as sentences to speak, in order: markdown and emoji gone, each line a sentence or more, none
 * over `MAX_SENTENCE`. Decimals ("1,412.50"), abbreviations ("e.g.") and ellipses inside a sentence don't
 * split it; "$12.50." at the end does. */
export function splitSentences(text: string): string[] {
  const sentences: string[] = [];
  for (const line of speakable(text).split("\n")) {
    let start = 0;
    const stops = /[.!?…]+["')”’\]]*/g;
    for (let m = stops.exec(line); m; m = stops.exec(line)) {
      const end = m.index + m[0].length;
      if (!endsSentence(line, end)) continue;
      sentences.push(line.slice(start, end).trim());
      start = end;
    }
    sentences.push(line.slice(start).trim());
  }
  return sentences.filter((s) => /[\p{L}\p{N}]/u.test(s)).flatMap(chunks);
}

/** Plays one clip; resolves when it ends, fails or is stopped. */
export type Player = (audio: Blob, signal: AbortSignal) => Promise<void>;

/** Plays through an HTMLAudioElement, which takes both audio/mpeg and audio/wav. A clip the browser won't
 * play (autoplay refused, a codec it lacks) resolves at once, like a failed fetch: skipped. */
export const playWithAudioElement: Player = (audio, signal) =>
  new Promise<void>((resolve) => {
    if (signal.aborted) return resolve();
    const url = URL.createObjectURL(audio);
    const element = new Audio(url);
    const done = () => {
      element.onended = element.onerror = null;
      signal.removeEventListener("abort", stopNow);
      element.pause();
      element.removeAttribute("src");
      URL.revokeObjectURL(url);
      resolve();
    };
    const stopNow = () => done();
    element.onended = done;
    element.onerror = done;
    signal.addEventListener("abort", stopNow, { once: true });
    element.play()?.catch(done);
  });

/** Asks the server to speak one sentence; null when it can't (a refusal, the daily cap, no connection). */
async function fetchSpeech(text: string, signal: AbortSignal): Promise<Blob | null> {
  try {
    const response = await fetch("/api/speech", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...csrfHeader() },
      credentials: "same-origin",
      body: JSON.stringify({ text }),
      signal,
    });
    if (!response.ok) return null;
    return await response.blob();
  } catch {
    return null;
  }
}

/** Speaks one reply at a time. `speak` stops whatever was playing and resolves when the new reply is done or
 * stopped; `stop` silences it at once and drops the sentences still being fetched. */
export class SpeechQueue {
  private current: AbortController | null = null;

  constructor(private readonly play: Player = playWithAudioElement) {}

  /** Whether a reply is being spoken (or fetched to be). */
  get active(): boolean {
    return this.current !== null;
  }

  async speak(text: string): Promise<void> {
    this.stop();
    const run = new AbortController();
    this.current = run;
    const sentences = splitSentences(text);
    try {
      let next = sentences.length > 0 ? fetchSpeech(sentences[0], run.signal) : null;
      for (let i = 0; i < sentences.length && next; i++) {
        const audio = await next;
        if (run.signal.aborted) return;
        // Ask for the next sentence while this one plays.
        next = i + 1 < sentences.length ? fetchSpeech(sentences[i + 1], run.signal) : null;
        if (audio) await this.play(audio, run.signal);
        if (run.signal.aborted) return;
      }
    } finally {
      if (this.current === run) this.current = null;
    }
  }

  stop(): void {
    this.current?.abort();
    this.current = null;
  }
}
