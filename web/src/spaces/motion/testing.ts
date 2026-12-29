import { vi } from "vitest";

/**
 * jsdom has no Web Animations API. These stand in for it so a test can see what a block asked the browser to animate,
 * which element, with what keyframes and timing, without running a clock.
 */
export type Call = { el: Element; keyframes: Keyframe[]; options: KeyframeAnimationOptions; cancelled: boolean; finish: () => void };

export function stubAnimate(): { calls: Call[]; restore: () => void } {
  const calls: Call[] = [];
  const proto = Element.prototype as unknown as { animate?: unknown };
  const had = proto.animate;
  proto.animate = function (this: Element, keyframes: Keyframe[], options: KeyframeAnimationOptions = {}) {
    const listeners = new Map<string, Array<() => void>>();
    const call: Call = { el: this, keyframes, options, cancelled: false, finish: () => listeners.get("finish")?.forEach((f) => f()) };
    calls.push(call);
    const total = Number(options.duration ?? 0);
    return {
      finished: new Promise(() => {}),
      effect: { getComputedTiming: () => ({ progress: 0.5, duration: total }) },
      cancel: () => {
        call.cancelled = true;
        listeners.get("cancel")?.forEach((f) => f());
      },
      addEventListener: (type: string, f: () => void) => listeners.set(type, [...(listeners.get(type) ?? []), f]),
    };
  };
  return { calls, restore: () => void (proto.animate = had) };
}

/** `matchMedia` for a test: motion allowed, or the person asked for less. */
export function allowMotion(allowed: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: !allowed && /reduce/.test(q),
    media: q,
    addEventListener() {},
    removeEventListener() {},
  }));
}

/** An IntersectionObserver that never reports anything; an element in the window is entered without one. */
export function quietObserver() {
  vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
}
