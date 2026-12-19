import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ChatHistory } from "../api";
import { mockApi } from "../testing";
import { ChatDrawer } from "./ChatDrawer";

afterEach(() => vi.restoreAllMocks());

const line = (id: number, role: "user" | "bot", text: string) => ({ id, role, text, at: "2026-12-01T00:00:00Z", channel: "web" as const });
const history = (...lines: ReturnType<typeof line>[]): ChatHistory => ({ lines, more: false, pending: null }) as ChatHistory;

function open(client: QueryClient) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ChatDrawer onClose={() => {}} onChanged={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("the chat's history while it opens", () => {
  it("holds a quiet placeholder, not a blank panel, until the history arrives", async () => {
    let answer!: (h: ChatHistory) => void;
    mockApi({ "GET /chat/history": () => new Promise((resolve) => (answer = resolve)) });
    open(new QueryClient());
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    answer(history(line(1, "user", "hello")));
    expect(await screen.findByText("hello")).toBeInTheDocument();
    expect(screen.queryByText("Loading…")).toBeNull();
  });

  it("opens on the last history it saw, then swaps in what the server says", async () => {
    const client = new QueryClient();
    client.setQueryData(["chat-history"], history(line(1, "user", "lunch was 12"), line(2, "bot", "Logged it.")));
    let answer!: (h: ChatHistory) => void;
    mockApi({ "GET /chat/history": () => new Promise((resolve) => (answer = resolve)) });
    open(client);
    // On the first frame, before any answer: the conversation is there and nothing says Loading.
    expect(screen.getByText("lunch was 12")).toBeInTheDocument();
    expect(screen.getByText("Logged it.")).toBeInTheDocument();
    expect(screen.queryByText("Loading…")).toBeNull();
    answer(history(line(1, "user", "lunch was 12"), line(2, "bot", "Logged it."), line(3, "user", "and coffee 4")));
    expect(await screen.findByText("and coffee 4")).toBeInTheDocument();
    expect(screen.getAllByText("lunch was 12")).toHaveLength(1);
    await waitFor(() => expect(client.getQueryData<ChatHistory>(["chat-history"])?.lines).toHaveLength(3));
  });
});
