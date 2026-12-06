import { afterEach, describe, expect, it, vi } from "vitest";

import { MAX_SENTENCE, playWithAudioElement, speakable, SpeechQueue, splitSentences, type Player } from "./speechQueue";

describe("splitSentences", () => {
  it("splits at sentence ends but not inside decimals, abbreviations or ellipses", () => {
    expect(splitSentences("You spent $1,412.50 this month. That's $12.50. Coffee, e.g. Kopi, was most of it!")).toEqual([
      "You spent $1,412.50 this month.",
      "That's $12.50.",
      "Coffee, e.g. Kopi, was most of it!",
    ]);
    expect(splitSentences("Hmm... let me see. Wait… Done? Yes.")).toEqual(["Hmm... let me see.", "Wait…", "Done?", "Yes."]);
    expect(splitSentences("Paid at 9 a.m. Then lunch.")).toEqual(["Paid at 9 a.m. Then lunch."]);
    expect(splitSentences('He said "fine." Then left.')).toEqual(['He said "fine."', "Then left."]);
  });

  it("drops markdown, links, emoji and empty lines, and treats each line as its own", () => {
    const reply = "**Logged** SGD 4.20 at Kopi ☕✅\n\n- Dining: *$80* left 👍🏽\n- See [your budgets](https://nexus.test/budgets)\n🎉";
    expect(splitSentences(reply)).toEqual(["Logged SGD 4.20 at Kopi", "Dining: $80 left", "See your budgets"]);
    expect(speakable("Set `dining_budget` to 400 🇸🇬")).toBe("Set dining_budget to 400");
    expect(splitSentences("")).toEqual([]);
    expect(splitSentences("🎉 ✨")).toEqual([]);
  });

  it("cuts a sentence too long for one request at a space", () => {
    const long = Array.from({ length: 120 }, (_, i) => `word${i}`).join(" ") + ".";
    const parts = splitSentences(long);
    expect(parts.length).toBeGreaterThan(1);
    expect(parts.every((p) => p.length <= MAX_SENTENCE)).toBe(true);
    expect(parts.join(" ")).toBe(long);
  });
});

/** A fetch for POST /api/speech that answers each sentence when the test says so. */
function speechServer() {
  const pending = new Map<string, (r: Response) => void>();
  const asked: string[] = [];
  const signals: AbortSignal[] = [];
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation((_url, init) => {
    const text = (JSON.parse(String(init?.body)) as { text: string }).text;
    asked.push(text);
    signals.push(init!.signal!);
    return new Promise<Response>((resolve, reject) => {
      pending.set(text, resolve);
      init?.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    });
  });
  const answer = (text: string, status = 200, type = "audio/mpeg") =>
    pending.get(text)!(new Response(status === 200 ? `audio:${text}` : "{}", { status, headers: { "Content-Type": type } }));
  return { fetch, asked, signals, answer };
}

/** A player that finishes each clip when the test says so. */
function fakePlayer() {
  const played: string[] = [];
  let finish: (() => void) | null = null;
  const play: Player = async (audio, signal) => {
    played.push(await audio.text());
    await new Promise<void>((resolve) => {
      finish = resolve;
      signal.addEventListener("abort", () => resolve());
    });
  };
  return { play, played, end: () => finish?.() };
}

describe("SpeechQueue", () => {
  it("asks for the first sentence at once, the next while one plays, and plays them in order", async () => {
    const server = speechServer();
    const player = fakePlayer();
    const queue = new SpeechQueue(player.play);
    const done = queue.speak("First one. Second one. Third one.");
    expect(server.asked).toEqual(["First one."]);
    const [, init] = server.fetch.mock.calls[0];
    expect(init).toMatchObject({ method: "POST", credentials: "same-origin" });
    expect((init?.headers as Record<string, string>)["X-CSRF-Token"]).toBeDefined();

    server.answer("First one.");
    await vi.waitFor(() => expect(player.played).toEqual(["audio:First one."]));
    expect(server.asked).toEqual(["First one.", "Second one."]); // fetched while the first plays
    server.answer("Second one.");
    player.end();
    await vi.waitFor(() => expect(player.played).toHaveLength(2));
    expect(server.asked).toHaveLength(3);
    server.answer("Third one.", 200, "audio/wav");
    player.end();
    await vi.waitFor(() => expect(player.played).toHaveLength(3));
    player.end();
    await done;
    expect(queue.active).toBe(false);
  });

  it("skips a sentence the server won't speak, without a word", async () => {
    const server = speechServer();
    const player = fakePlayer();
    const done = new SpeechQueue(player.play).speak("One. Two. Three.");
    server.answer("One.", 429);
    await vi.waitFor(() => expect(server.asked).toContain("Two."));
    server.answer("Two.");
    await vi.waitFor(() => expect(player.played).toEqual(["audio:Two."]));
    server.answer("Three.", 502);
    player.end();
    await done;
    expect(player.played).toEqual(["audio:Two."]);
  });

  it("stop silences the clip and drops the sentences still being fetched", async () => {
    const server = speechServer();
    const player = fakePlayer();
    const queue = new SpeechQueue(player.play);
    const done = queue.speak("One. Two. Three.");
    server.answer("One.");
    await vi.waitFor(() => expect(player.played).toHaveLength(1));
    expect(queue.active).toBe(true);
    queue.stop();
    await done;
    expect(server.signals.every((s) => s.aborted)).toBe(true);
    expect(server.asked).toEqual(["One.", "Two."]);
    expect(player.played).toEqual(["audio:One."]);
    expect(queue.active).toBe(false);
  });

  it("a new reply stops the one before", async () => {
    const server = speechServer();
    const player = fakePlayer();
    const queue = new SpeechQueue(player.play);
    const first = queue.speak("Old reply.");
    const second = queue.speak("New reply.");
    await first;
    expect(server.signals[0].aborted).toBe(true);
    server.answer("New reply.");
    await vi.waitFor(() => expect(player.played).toEqual(["audio:New reply."]));
    player.end();
    await second;
  });
});

/** A stand-in for HTMLAudioElement: play() starts, the test ends it or fails it. */
class FakeAudio {
  static made: FakeAudio[] = [];
  static refuse = false;
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  paused = true;
  constructor(public src: string) {
    FakeAudio.made.push(this);
  }
  play() {
    if (FakeAudio.refuse) return Promise.reject(new DOMException("autoplay", "NotAllowedError"));
    this.paused = false;
    return Promise.resolve();
  }
  pause() {
    this.paused = true;
  }
  removeAttribute() {
    this.src = "";
  }
}

describe("playWithAudioElement", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    FakeAudio.made = [];
    FakeAudio.refuse = false;
  });

  function stubs() {
    vi.stubGlobal("Audio", FakeAudio);
    const revoke = vi.fn();
    vi.stubGlobal("URL", Object.assign(Object.create(URL), { createObjectURL: () => "blob:clip", revokeObjectURL: revoke }));
    return revoke;
  }

  it("plays mp3 and wav alike, resolving when the clip ends and letting its URL go", async () => {
    const revoke = stubs();
    for (const type of ["audio/mpeg", "audio/wav"]) {
      const played = playWithAudioElement(new Blob(["x"], { type }), new AbortController().signal);
      const audio = FakeAudio.made.at(-1)!;
      expect(audio.src).toBe("blob:clip");
      expect(audio.paused).toBe(false);
      audio.onended?.();
      await played;
    }
    expect(revoke).toHaveBeenCalledTimes(2);
  });

  it("resolves at once when stopped, when the clip fails, or when the browser won't play", async () => {
    stubs();
    const stop = new AbortController();
    const stopped = playWithAudioElement(new Blob(["x"]), stop.signal);
    stop.abort();
    await stopped;
    expect(FakeAudio.made[0].paused).toBe(true);

    const failed = playWithAudioElement(new Blob(["x"]), new AbortController().signal);
    FakeAudio.made[1].onerror?.();
    await failed;

    FakeAudio.refuse = true;
    await playWithAudioElement(new Blob(["x"]), new AbortController().signal);
  });
});
