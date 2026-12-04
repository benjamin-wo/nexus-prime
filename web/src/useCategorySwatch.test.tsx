import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { mockApi } from "./testing";
import { swatchFor, useCategorySwatch } from "./useCategorySwatch";

describe("swatchFor", () => {
  const colours = { "Dining Out": 2, Groceries: 1, Weird: 9 };

  it("names the slot's swatch, and everything else the stone", () => {
    expect(swatchFor(colours, "Groceries")).toBe("sw-1");
    expect(swatchFor(colours, "Dining Out")).toBe("sw-2");
    expect(swatchFor(colours, "Health")).toBe("rest");
    expect(swatchFor(colours, "Weird")).toBe("rest"); // not one of the four
    expect(swatchFor(colours, "constructor")).toBe("rest");
    expect(swatchFor(colours, null)).toBe("rest");
    expect(swatchFor(colours, undefined)).toBe("rest");
  });

  it("is the stone for every category until the colours are known", () => {
    expect(swatchFor(undefined, "Groceries")).toBe("rest");
  });
});

describe("useCategorySwatch", () => {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
  );

  it("is the stone while loading, then the server's colour, whatever order a screen lists them in", async () => {
    mockApi({ "GET /categories/colours": () => ({ "Dining Out": 2, Groceries: 1 }) });
    const { result } = renderHook(() => useCategorySwatch(), { wrapper });
    expect(result.current("Dining Out")).toBe("rest");
    await waitFor(() => expect(result.current("Dining Out")).toBe("sw-2"));
    expect(result.current("Groceries")).toBe("sw-1");
    expect(result.current("Transport")).toBe("rest");
  });

  it("stays on the stone when the colours can't be loaded", async () => {
    const calls = mockApi({});
    const { result } = renderHook(() => useCategorySwatch(), { wrapper });
    await waitFor(() => expect(calls.length).toBeGreaterThan(0));
    expect(result.current("Dining Out")).toBe("rest");
  });
});
