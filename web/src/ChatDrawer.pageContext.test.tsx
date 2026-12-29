import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ChatDrawer } from "./components/ChatDrawer";
import { SPACE_CHANGED_EVENT } from "./spaceChat";
import { mockApi } from "./testing";

// The open page goes with a message only when GET /config says the server takes it.

const TRIP = "3f2b8c1e-5a47-4d0e-9a53-6c1f0b7d2e44";
const history = () => ({ lines: [], more: false, pending: null });
const replies = [{ text: "Done.", buttons: [] }];

function drawer(route: string, props: { onChanged?: () => void; client?: QueryClient } = {}) {
  const client = props.client ?? new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <ChatDrawer onClose={() => {}} onChanged={props.onChanged ?? (() => {})} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function say(text: string) {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Message"), text);
  await user.click(screen.getByRole("button", { name: "Send" }));
  return user;
}

// The plain endpoint stands in for the stream (the stream answers 404, so the message goes the usual way),
// and the stream's own body is noted too.
function api(config: unknown | Response) {
  return mockApi({
    "GET /config": () => config,
    "GET /chat/history": history,
    "POST /chat/stream": () => new Response("{}", { status: 404 }),
    "POST /chat": () => replies,
  });
}
const sent = (calls: ReturnType<typeof api>, path: string) => calls.filter((c) => c.method === "POST" && c.path === path).map((c) => c.body);

beforeEach(() => {
  vi.stubGlobal("matchMedia", undefined);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the open page goes with a message", () => {
  it("on the stream and the plain endpoint, as a kind and an id and no label", async () => {
    const calls = api({ bot_username: "b", page_context: true });
    drawer(`/travel/trips/${TRIP}?tab=money&day=2026-11-14&title=Kyoto`);
    await say("what is this?");
    await screen.findByText("Done.");
    const context = { kind: "trip", id: TRIP, tab: "money", day: "2026-11-14" };
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "what is this?", context }]);
    expect(sent(calls, "/chat")).toEqual([{ message: "what is this?", context }]);
  });

  it("is read when the message is sent, not when the chat opened", async () => {
    const calls = api({ bot_username: "b", page_context: true });
    function Go() {
      const navigate = useNavigate();
      return <button onClick={() => navigate("/accounting/ledger")}>Go to the ledger</button>;
    }
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={["/accounting/budgets"]}>
          <ChatDrawer onClose={() => {}} onChanged={() => {}} />
          <Go />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Budget")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Go to the ledger" }));
    expect(screen.getByText("Ledger")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Message"), "this one?");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Done.");
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "this one?", context: { kind: "ledger" } }]);
  });

  it("carries a voice note's context as one JSON field", async () => {
    class Recorder {
      static isTypeSupported = () => true;
      state = "inactive";
      mimeType = "audio/webm";
      ondataavailable: ((e: { data: Blob }) => void) | null = null;
      onstop: (() => void) | null = null;
      start() {
        this.state = "recording";
      }
      stop() {
        this.ondataavailable?.({ data: new Blob(["v"]) });
        this.onstop?.();
      }
    }
    vi.stubGlobal("MediaRecorder", Recorder);
    Object.defineProperty(navigator, "mediaDevices", { value: { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) }, configurable: true });
    const calls = mockApi({
      "GET /config": () => ({ bot_username: "b", page_context: true }),
      "GET /chat/history": history,
      "POST /chat/voice": () => replies,
    });
    drawer("/investment/stocks/AMD");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Talk to Prime" }));
    await user.click(await screen.findByRole("button", { name: "Stop" }));
    await screen.findByText("Done.");
    const form = calls.find((c) => c.path === "/chat/voice")?.body as FormData;
    expect(JSON.parse(String(form.get("context")))).toEqual({ kind: "stock", id: "AMD" });
    Reflect.deleteProperty(navigator, "mediaDevices");
  });

  it("has no context on a page without a kind, and none for voice either", async () => {
    const calls = api({ bot_username: "b", page_context: true });
    drawer("/settings/email");
    expect(screen.queryByRole("group", { name: "The page Prime can see" })).not.toBeInTheDocument();
    await say("hello");
    await screen.findByText("Done.");
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "hello" }]);
  });
});

describe("an older server, or no answer from config", () => {
  it.each([
    ["config says nothing of it", { bot_username: "b" }],
    ["config says no", { bot_username: "b", page_context: false }],
    ["config failed", new Response("{}", { status: 500 })],
  ])("sends nothing and shows no chip when %s", async (_why, config) => {
    const calls = api(config);
    drawer(`/travel/trips/${TRIP}`);
    await say("hi");
    await screen.findByText("Done.");
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "hi" }]);
    expect(sent(calls, "/chat")).toEqual([{ message: "hi" }]);
    expect(screen.queryByText("This trip")).not.toBeInTheDocument();
  });

  it("is not sent a field an old server would refuse, even on the first message as the chat opens", async () => {
    const calls = api({ bot_username: "b" });
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/accounting/ledger"]}>
          <ChatDrawer ask="What's this?" askKey={1} onClose={() => {}} onChanged={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByText("Done.");
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "What's this?" }]);
  });

  it("does send it on that first message when the server takes it", async () => {
    const calls = api({ bot_username: "b", page_context: true });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={["/accounting/ledger"]}>
          <ChatDrawer ask="What's this?" askKey={1} onClose={() => {}} onChanged={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByText("Done.");
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "What's this?", context: { kind: "ledger" } }]);
  });
});

describe("the chip", () => {
  it("says what the chat is looking at in generic words, and is a polite status", async () => {
    api({ bot_username: "b", page_context: true });
    drawer(`/travel/trips/${TRIP}`);
    const chip = await screen.findByRole("group", { name: "The page Prime can see" });
    const status = within(chip).getByRole("status");
    expect(status).toHaveTextContent("This trip");
    expect(status).toHaveTextContent("Prime can see this page");
    expect(chip.textContent).not.toContain(TRIP);
    expect(within(chip).getByRole("button", { name: "Stop sharing this page with Prime" })).toBeInTheDocument();
  });

  it("turns off for this chat: nothing is sent, it says so, and it can be turned back on", async () => {
    const calls = api({ bot_username: "b", page_context: true });
    drawer("/accounting/budgets");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Stop sharing this page with Prime" }));
    expect(screen.getByText("Page not shared")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Message"), "one");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Done.");
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "one" }]);

    await user.click(screen.getByRole("button", { name: "Share this page with Prime" }));
    expect(screen.getByText("Budget")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Message"), "two");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(sent(calls, "/chat/stream")).toHaveLength(2));
    expect(sent(calls, "/chat/stream")[1]).toEqual({ message: "two", context: { kind: "budget" } });
  });

  it("is on again in a new chat", async () => {
    api({ bot_username: "b", page_context: true });
    const first = drawer("/accounting/budgets");
    await userEvent.click(await screen.findByRole("button", { name: "Stop sharing this page with Prime" }));
    first.unmount();
    drawer("/accounting/budgets");
    expect(await screen.findByRole("button", { name: "Stop sharing this page with Prime" })).toBeInTheDocument();
  });
});

describe("over a space", () => {
  it("shortens the sheet there and nowhere else", async () => {
    api({ bot_username: "b", page_context: true });
    const space = drawer("/spaces/sp-1");
    expect(await screen.findByRole("dialog")).toHaveClass("drawer-over-page");
    space.unmount();
    drawer("/accounting/budgets");
    expect(await screen.findByRole("dialog")).not.toHaveClass("drawer-over-page");
  });

  it("sends the space, and tells its page a reply may have changed it, before the page is refreshed", async () => {
    const calls = api({ bot_username: "b", page_context: true });
    const order: string[] = [];
    const heard = (e: Event) => order.push(`event:${(e as CustomEvent).detail.spaceId}`);
    window.addEventListener(SPACE_CHANGED_EVENT, heard);
    drawer("/spaces/sp-1", { onChanged: () => order.push("refresh") });
    await say("add a task");
    await screen.findByText("Done.");
    window.removeEventListener(SPACE_CHANGED_EVENT, heard);
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "add a task", context: { kind: "space", id: "sp-1" } }]);
    expect(order).toEqual(["event:sp-1", "refresh"]);
  });

  it("tells no page about a reply elsewhere", async () => {
    api({ bot_username: "b", page_context: true });
    const heard = vi.fn();
    window.addEventListener(SPACE_CHANGED_EVENT, heard);
    drawer("/accounting/budgets");
    await say("hi");
    await screen.findByText("Done.");
    window.removeEventListener(SPACE_CHANGED_EVENT, heard);
    expect(heard).not.toHaveBeenCalled();
  });

  it("offers starters that suit any space, not the general ones, and drops the empty-chat logo", async () => {
    api({ bot_username: "b", page_context: true });
    drawer("/spaces/sp-1");
    const starters = await screen.findByRole("group", { name: "Suggestions" });
    expect(within(starters).getAllByRole("button").map((b) => b.textContent)).toEqual(["Log a result", "What's next?", "Change this page"]);
    expect(screen.queryByText("How's my dining budget?")).not.toBeInTheDocument();
    expect(document.querySelector(".chat-hush")).toBeNull();
  });

  it("keeps the general starters and the logo everywhere else", async () => {
    api({ bot_username: "b", page_context: true });
    drawer("/accounting/budgets");
    expect(await screen.findByRole("button", { name: "How's my dining budget?" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Log a result" })).not.toBeInTheDocument();
    expect(document.querySelector(".chat-hush")).not.toBeNull();
  });

  it("fills the box for a starter that needs detail, and sends one that doesn't", async () => {
    const calls = api({ bot_username: "b", page_context: true });
    drawer("/spaces/sp-1");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Log a result" }));
    const box = screen.getByLabelText("Message") as HTMLInputElement;
    expect(box.value).toBe("Log a result: ");
    expect(box).toHaveFocus();
    expect(box.selectionStart).toBe(box.value.length);
    expect(sent(calls, "/chat/stream")).toEqual([]);

    await user.clear(box);
    await user.click(screen.getByRole("button", { name: "What's next?" }));
    await screen.findByText("Done.");
    expect(sent(calls, "/chat/stream")).toEqual([{ message: "What's next?", context: { kind: "space", id: "sp-1" } }]);
  });

  it("shows the space's title in the chip when the page has it cached, and never sends it", async () => {
    const calls = api({ bot_username: "b", page_context: true });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(["space", "sp-1"], { id: "sp-1", title: "Spring 10K" });
    drawer("/spaces/sp-1", { client });
    const chip = await screen.findByRole("group", { name: "The page Prime can see" });
    expect(chip).toHaveTextContent("Spring 10K");
    await say("hi");
    await screen.findByText("Done.");
    expect(JSON.stringify(sent(calls, "/chat/stream"))).not.toContain("Spring");
    // Not fetched here: nothing asked for the space.
    expect(calls.some((c) => c.path.startsWith("/spaces"))).toBe(false);
  });

  it("says This space when the title isn't cached", async () => {
    api({ bot_username: "b", page_context: true });
    drawer("/spaces/sp-2");
    expect(await screen.findByRole("group", { name: "The page Prime can see" })).toHaveTextContent("This space");
  });
});
