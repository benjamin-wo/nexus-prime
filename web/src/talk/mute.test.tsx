import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { isMuted, setMuted, useMute } from "./mute";

afterEach(() => localStorage.clear());

describe("mute", () => {
  it("is remembered per person", () => {
    expect(isMuted("555")).toBe(false);
    setMuted("555", true);
    expect(isMuted("555")).toBe(true);
    expect(isMuted("666")).toBe(false);
    setMuted("555", false);
    expect(isMuted("555")).toBe(false);
    // Nobody signed in: never muted, nothing kept.
    setMuted(null, true);
    expect(isMuted(null)).toBe(false);
    expect(localStorage.length).toBe(0);
  });

  it("speaks when storage is blocked, and muting still works for the page", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    expect(isMuted("555")).toBe(false);
    expect(() => setMuted("555", true)).not.toThrow();
    const { result } = renderHook(() => useMute("555"));
    act(() => result.current[1](true));
    expect(result.current[0]).toBe(true);
  });

  it("useMute reads the signed-in person's switch and keeps each change", () => {
    setMuted("666", true);
    const { result, rerender } = renderHook(({ user }) => useMute(user), { initialProps: { user: "555" } });
    expect(result.current[0]).toBe(false);
    act(() => result.current[1](true));
    expect(result.current[0]).toBe(true);
    expect(isMuted("555")).toBe(true);
    rerender({ user: "666" });
    expect(result.current[0]).toBe(true);
    act(() => result.current[1](false));
    expect(isMuted("666")).toBe(false);
    rerender({ user: "555" });
    expect(result.current[0]).toBe(true);
  });
});
