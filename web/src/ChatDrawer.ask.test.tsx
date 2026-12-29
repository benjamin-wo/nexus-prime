import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, waitFor } from "@testing-library/react";
import { StrictMode, type ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ChatDrawer } from "./components/ChatDrawer";

const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });

/** The chat's endpoints: an empty history, and one reply to every message sent. Returns the messages sent. */
function chatApi(): string[] {
  const sent: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = new URL(String(input), "http://localhost").pathname.replace(/^\/api/, "");
    if (path === "/chat/history") return json({ lines: [], more: false, pending: null });
    if (path === "/chat/stream" || path === "/chat") {
      sent.push(JSON.parse(String(init?.body)).message);
      const replies = [{ text: "ok", buttons: [] }];
      return path === "/chat"
        ? json(replies)
        : new Response(`event: replies\ndata: ${JSON.stringify(replies)}\n\n`, { status: 200, headers: { "Content-Type": "text/event-stream" } });
    }
    return json({ detail: "not mocked" }, 404);
  });
  return sent;
}

function mount(props: { ask?: string; askKey?: number }, strict = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const tree = (p: { ask?: string; askKey?: number }): ReactNode => {
    const page = (
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <ChatDrawer {...p} onClose={() => {}} onChanged={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>
    );
    return strict ? <StrictMode>{page}</StrictMode> : page;
  };
  const view = render(tree(props));
  return (next: { ask?: string; askKey?: number }) => view.rerender(tree(next));
}

afterEach(() => vi.restoreAllMocks());

describe("ChatDrawer sending a question asked from a page", () => {
  it("sends a second, different question while the drawer is still open", async () => {
    const sent = chatApi();
    const update = mount({ ask: "How is my Kyoto trip looking?" });
    await waitFor(() => expect(sent).toEqual(["How is my Kyoto trip looking?"]));
    await waitFor(() => expect(document.querySelector('[aria-busy="true"]')).toBeNull());
    update({ ask: "What is left in the budget?" });
    await waitFor(() => expect(sent).toEqual(["How is my Kyoto trip looking?", "What is left in the budget?"]));
  });

  it("sends the very same question again when the page asks again with a new key", async () => {
    const sent = chatApi();
    const update = mount({ ask: "Same question", askKey: 1 });
    await waitFor(() => expect(sent).toEqual(["Same question"]));
    update({ ask: "Same question", askKey: 2 });
    await waitFor(() => expect(sent).toEqual(["Same question", "Same question"]));
  });

  it("sends a question once under StrictMode's double effects, and a re-render does not send it again", async () => {
    const sent = chatApi();
    const update = mount({ ask: "Once only", askKey: 1 }, true);
    await waitFor(() => expect(sent).toEqual(["Once only"]));
    update({ ask: "Once only", askKey: 1 });
    await new Promise((r) => setTimeout(r, 50));
    expect(sent).toEqual(["Once only"]);
  });
});
