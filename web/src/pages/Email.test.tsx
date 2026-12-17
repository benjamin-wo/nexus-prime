import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { mockApi, renderWithProviders } from "../testing";
import { EmailPage } from "./Email";

vi.mock("../telegram", () => ({ openExternal: vi.fn() }));
import { openExternal } from "../telegram";

const me = { user: { telegram_user_id: 2, role: "member", home_currency: "SGD", timezone: "Asia/Singapore" }, csrf_token: "c" } as never;
const nothing = { available: true, forwarding_available: false, connections: [], emails: [] };

afterEach(() => {
  vi.restoreAllMocks();
  vi.mocked(openExternal).mockClear();
});

describe("connecting Gmail from an empty Receipts by email page", () => {
  it("asks for a link, disables the button while it waits, and opens the link outside the app", async () => {
    let answer: (r: unknown) => void = () => {};
    const calls = mockApi({
      "GET /email": () => nothing,
      "POST /email/link": () => new Promise((resolve) => (answer = resolve)),
    });
    renderWithProviders(<EmailPage me={me} />);
    const user = userEvent.setup();
    expect(await screen.findByText("No email is connected.")).toBeInTheDocument();
    expect(screen.getByText(/ask Nexus in chat/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Connect Gmail" }));
    expect(screen.getByRole("button", { name: "Connect Gmail" })).toBeDisabled();
    expect(openExternal).not.toHaveBeenCalled();

    answer({ url: "https://nexus.example/connect/gmail?t=abc" });
    await waitFor(() => expect(openExternal).toHaveBeenCalledWith("https://nexus.example/connect/gmail?t=abc"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Connect Gmail" })).toBeEnabled());
    expect(calls.filter((c) => c.method === "POST" && c.path === "/email/link")).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();

    // A browser that blocked the page still gets a way in, with the same link.
    vi.mocked(openExternal).mockClear();
    await user.click(screen.getByRole("button", { name: "Open the sign-in page" }));
    expect(openExternal).toHaveBeenCalledWith("https://nexus.example/connect/gmail?t=abc");
  });

  it("says plainly that Gmail isn't set up when the server answers 404", async () => {
    mockApi({
      "GET /email": () => nothing,
      "POST /email/link": () => new Response(JSON.stringify({ detail: "connecting Gmail isn't set up on this server" }), { status: 404 }),
    });
    renderWithProviders(<EmailPage me={me} />);
    await userEvent.click(await screen.findByRole("button", { name: "Connect Gmail" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Connecting Gmail isn't set up here.");
    expect(openExternal).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Connect Gmail" })).toBeEnabled();
  });

  it("shows a retryable message on any other error, and works on the second try", async () => {
    let tries = 0;
    mockApi({
      "GET /email": () => nothing,
      "POST /email/link": () =>
        ++tries === 1
          ? new Response(JSON.stringify({ detail: "Nexus is busy" }), { status: 500 })
          : { url: "https://nexus.example/connect/gmail?t=xyz" },
    });
    renderWithProviders(<EmailPage me={me} />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect Gmail" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't start connecting Gmail. Please try again.");
    expect(openExternal).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Connect Gmail" }));
    await waitFor(() => expect(openExternal).toHaveBeenCalledWith("https://nexus.example/connect/gmail?t=xyz"));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
