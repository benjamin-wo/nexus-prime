import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, it } from "vitest";

import { type SpaceDetail, spaceKey, useSpaceCache } from "./spaces";

it("never lets an older answer replace a newer one: two quick +1 taps answered out of order", () => {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const { result } = renderHook(() => useSpaceCache(), { wrapper });
  const at = (version: number) => ({ id: "s1", version }) as SpaceDetail;
  const held = () => client.getQueryData<SpaceDetail>(spaceKey.one("s1"))?.version;

  result.current.put(at(4));
  result.current.put(at(6));
  result.current.put(at(5));
  expect(held()).toBe(6);
  result.current.put(at(7));
  expect(held()).toBe(7);
});
