import { expect, test, type Page, type WebSocketRoute } from "@playwright/test";

import {
  kyotoComparisonScreen,
  kyotoMoodboardScreen,
  kyotoReaderScreen,
  kyotoTimelineScreen,
} from "../src/unreleased/stage/templates/fixtures";
import type { ClientMessage, ServerMessage, StageScreen, StageSummary } from "../src/unreleased/stage/types";
import { fakeApi } from "./fake-api";

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface FakeStageServer {
  readonly ready: Promise<void>;
  readonly sent: ClientMessage[];
  send: (msg: ServerMessage) => void;
  waitForClient: <T extends ClientMessage = ClientMessage>(
    predicate: (msg: ClientMessage) => msg is T,
    timeoutMs?: number,
  ) => Promise<T>;
}

/** Scripted fake WebSocket server for `/api/unreleased/stage/ws`: records client messages and pushes server messages. */
async function setupStage(page: Page): Promise<FakeStageServer> {
  await fakeApi(page, { member: true });

  // Prevent fixture image URLs (example.com) from hitting the network so tests stay offline and deterministic.
  await page.route("https://example.com/**", (route) => route.abort());

  let socket: WebSocketRoute | null = null;
  let resolveReady!: () => void;
  const ready = new Promise<void>((resolve) => {
    resolveReady = resolve;
  });

  const sent: ClientMessage[] = [];
  const waiters: Array<{
    predicate: (msg: ClientMessage) => boolean;
    resolve: (msg: ClientMessage) => void;
  }> = [];

  await page.routeWebSocket("**/api/unreleased/stage/ws", (ws) => {
    socket = ws;
    ws.onMessage((raw) => {
      if (typeof raw !== "string") return;
      let parsed: ClientMessage;
      try {
        parsed = JSON.parse(raw) as ClientMessage;
      } catch {
        return;
      }
      sent.push(parsed);
      for (let i = waiters.length - 1; i >= 0; i -= 1) {
        if (waiters[i].predicate(parsed)) {
          const [matched] = waiters.splice(i, 1);
          matched.resolve(parsed);
        }
      }
    });
    resolveReady();
  });

  await page.goto("/unreleased/stage");
  await ready;

  return {
    ready,
    sent,
    send(msg: ServerMessage) {
      if (!socket) throw new Error("Stage WebSocket is not connected");
      socket.send(JSON.stringify(msg));
    },
    waitForClient<T extends ClientMessage = ClientMessage>(
      predicate: (msg: ClientMessage) => msg is T,
      timeoutMs = 5000,
    ): Promise<T> {
      const existing = sent.find(predicate);
      if (existing) return Promise.resolve(existing);
      return new Promise<T>((resolve, reject) => {
        const entry = {
          predicate: predicate as (msg: ClientMessage) => boolean,
          resolve: (msg: ClientMessage) => {
            clearTimeout(timer);
            resolve(msg as T);
          },
        };
        const timer = setTimeout(() => {
          const idx = waiters.indexOf(entry);
          if (idx >= 0) waiters.splice(idx, 1);
          reject(new Error(`Timed out after ${timeoutMs}ms waiting for client message. Received: ${JSON.stringify(sent)}`));
        }, timeoutMs);
        waiters.push(entry);
      });
    },
  };
}

function toSummary(screen: StageScreen): StageSummary {
  return {
    screen_id: screen.screen_id,
    template: screen.template,
    title: screen.title,
    crumb: screen.crumb,
    pinned: screen.pinned,
    created_at: screen.created_at,
  };
}

function boxesIntersect(a: Box, b: Box): boolean {
  return a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y;
}

test("1. lock-on latency: stage.target highlights anchor badges #1 and #2 within 200 ms", async ({ page }) => {
  const server = await setupStage(page);
  server.send({ type: "stage.sync", active: kyotoMoodboardScreen, recent: [] });

  await expect(page.locator(".stage-moodboard-tile")).toHaveCount(4);

  const deliveredAt = await page.evaluate(() => {
    const win = window as unknown as { __stageTargetObservedAt?: number };
    win.__stageTargetObservedAt = undefined;

    const bothTargeted = () => {
      const b1 = document.querySelector('.stage-anchor[data-anchor="#1"]');
      const b2 = document.querySelector('.stage-anchor[data-anchor="#2"]');
      return Boolean(
        b1 &&
          b2 &&
          b1.getAttribute("data-targeted") === "true" &&
          b2.getAttribute("data-targeted") === "true" &&
          b1.classList.contains("stage-anchor-targeted") &&
          b2.classList.contains("stage-anchor-targeted"),
      );
    };

    const observer = new MutationObserver(() => {
      if (bothTargeted()) {
        win.__stageTargetObservedAt = performance.now();
        observer.disconnect();
      }
    });
    observer.observe(document.body, { subtree: true, attributes: true, childList: true });
    return performance.now();
  });

  server.send({
    type: "stage.target",
    screen_id: kyotoMoodboardScreen.screen_id,
    anchors: ["#1", "#2"],
    status_pill: "Comparing #1 and #2",
  });

  const handle = await page.waitForFunction(() => {
    const win = window as unknown as { __stageTargetObservedAt?: number };
    return typeof win.__stageTargetObservedAt === "number" ? win.__stageTargetObservedAt : false;
  });
  const observedAt = (await handle.jsonValue()) as number;
  const deltaMs = observedAt - deliveredAt;

  expect(deltaMs).toBeGreaterThanOrEqual(0);
  expect(deltaMs).toBeLessThan(200);
  await expect(page.locator('.stage-anchor[data-anchor="#1"]')).toHaveAttribute("data-state", "targeted");
  await expect(page.locator('.stage-anchor[data-anchor="#2"]')).toHaveAttribute("data-state", "targeted");
  await expect(page.locator('.stage-anchor[data-anchor="#3"]')).toHaveAttribute("data-state", "normal");
  await expect(page.locator('.stage-anchor[data-anchor="#4"]')).toHaveAttribute("data-state", "normal");
});

test("2. push folds previous screen into Recent Screens rail and cached recall restores without push", async ({
  page,
}) => {
  const server = await setupStage(page);
  server.send({ type: "stage.sync", active: null, recent: [] });
  server.send({ type: "stage.push", screen: kyotoMoodboardScreen });
  await expect(page.locator(".stage-moodboard")).toBeVisible();

  server.send({ type: "stage.push", screen: kyotoComparisonScreen });
  await expect(page.locator(".stage-compare")).toBeVisible();
  await expect(page.getByText("Crowds before 9 am")).toBeVisible();

  const rail = page.getByRole("region", { name: "Recent screens" });
  const moodboardCard = rail.getByRole("button", { name: /Kyoto areas for late March/ });
  await expect(moodboardCard).toBeVisible();

  const recallPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "stage.action" }> =>
      msg.type === "stage.action" && msg.action === "recall",
  );
  await moodboardCard.click();
  const recallMsg = await recallPromise;
  expect(recallMsg).toMatchObject({
    type: "stage.action",
    screen_id: kyotoComparisonScreen.screen_id,
    action: "recall",
    payload: { target_screen_id: kyotoMoodboardScreen.screen_id },
  });

  // Server recalls cached moodboard via stage.nav without sending a new stage.push.
  server.send({
    type: "stage.nav",
    screen_id: kyotoComparisonScreen.screen_id,
    action: "recall",
    target_id: kyotoMoodboardScreen.screen_id,
    echo: "← Moodboard",
  });

  await expect(page.locator(".stage-moodboard")).toBeVisible();
  await expect(page.locator(".stage-moodboard-tile")).toHaveCount(4);
  await expect(rail.getByRole("button", { name: /Higashiyama vs Okazaki/ })).toBeVisible();
});

test("3. tap -> backend: moodboard tile #2 sends select_anchor and reader pin toggle sends pin", async ({ page }) => {
  const server = await setupStage(page);
  server.send({ type: "stage.sync", active: kyotoMoodboardScreen, recent: [] });

  const selectPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "stage.action" }> =>
      msg.type === "stage.action" && msg.action === "select_anchor",
  );
  await page.locator('.stage-moodboard-tile[data-anchor-ref="#2"]').click();
  const selectMsg = await selectPromise;
  expect(selectMsg).toMatchObject({
    type: "stage.action",
    screen_id: kyotoMoodboardScreen.screen_id,
    action: "select_anchor",
    anchor: "#2",
  });

  server.send({ type: "stage.push", screen: kyotoReaderScreen });
  const pinButton = page.getByRole("button", { name: "Pin Okazaki as basecamp" });
  await expect(pinButton).toBeVisible();

  const pinPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "stage.action" }> =>
      msg.type === "stage.action" && msg.action === "pin",
  );
  await pinButton.click();
  const pinMsg = await pinPromise;
  expect(pinMsg).toMatchObject({
    type: "stage.action",
    screen_id: kyotoReaderScreen.screen_id,
    action: "pin",
  });
});

test("4. co-edit: drag reorder, conflict fix pill, undo chip lifecycle, tab switch and nav echo", async ({ page }) => {
  const server = await setupStage(page);

  // Build pre-drag Day 1 where Lunch is at index 3 and Kiyomizu-dera is at index 4 (no issues yet).
  const day1 = kyotoTimelineScreen.payload.days[0];
  const preDragSlots = [...day1.slots];
  const kiyomizuIdx = preDragSlots.findIndex((s) => s.slot_id === "slot_kiyomizu");
  const lunchIdx = preDragSlots.findIndex((s) => s.slot_id === "slot_lunch");
  [preDragSlots[kiyomizuIdx], preDragSlots[lunchIdx]] = [preDragSlots[lunchIdx], preDragSlots[kiyomizuIdx]];

  const initialTimeline: StageScreen<"itinerary_timeline"> = {
    ...kyotoTimelineScreen,
    payload: {
      ...kyotoTimelineScreen.payload,
      days: [{ ...day1, slots: preDragSlots }, ...kyotoTimelineScreen.payload.days.slice(1)],
      issues: [],
    },
  };

  server.send({ type: "stage.sync", active: initialTimeline, recent: [] });
  await expect(page.locator(".stage-slot-card")).toHaveCount(6);

  const kiyomizuCard = page.locator('.stage-slot-card[data-slot-id="slot_kiyomizu"]');
  const kiyomizuGrip = page.getByRole("button", { name: "Reorder Kiyomizu-dera" });
  const lunchCard = page.locator('.stage-slot-card[data-slot-id="slot_lunch"]');

  await kiyomizuGrip.scrollIntoViewIfNeeded();
  const gripBox = await kiyomizuGrip.boundingBox();
  const kiyomizuBox = await kiyomizuCard.boundingBox();
  const lunchBox = await lunchCard.boundingBox();
  expect(gripBox).not.toBeNull();
  expect(kiyomizuBox).not.toBeNull();
  expect(lunchBox).not.toBeNull();

  // Drag Kiyomizu-dera above Lunch using dnd-kit's MouseSensor (press, move past 5px threshold in steps, release).
  const startX = gripBox!.x + gripBox!.width / 2;
  const startY = gripBox!.y + gripBox!.height / 2;
  const deltaY = lunchBox!.y + lunchBox!.height / 2 - (kiyomizuBox!.y + kiyomizuBox!.height / 2);

  const reorderPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "stage.action" }> =>
      msg.type === "stage.action" && msg.action === "reorder_slot",
  );

  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX, startY - 10, { steps: 3 });
  await page.mouse.move(startX, startY + deltaY, { steps: 15 });
  await page.mouse.up();

  const reorderMsg = await reorderPromise;
  expect(reorderMsg).toMatchObject({
    type: "stage.action",
    screen_id: kyotoTimelineScreen.screen_id,
    action: "reorder_slot",
    payload: {
      day_key: "day_1",
      slot_id: "slot_kiyomizu",
      new_index: 3,
    },
  });

  // Push patched itinerary with Kiyomizu-dera above Lunch, changed_refs, and the transit_gap issue.
  server.send({
    type: "stage.patch",
    screen: kyotoTimelineScreen,
    changed_refs: ["#4", "#5"],
    undoable: true,
  });

  const conflictPill = page.locator('.stage-issue-pill[data-issue-kind="transit_gap"]');
  await expect(conflictPill).toBeVisible();
  await expect(conflictPill).toContainText("38 min transit, tight for 12:00 lunch");

  const fixButton = conflictPill.getByRole("button", { name: /12:45/ });
  await expect(fixButton).toBeVisible();

  const undoChip = page.locator(".stage-undo-chip");
  await expect(undoChip).toBeVisible();

  const fixPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "stage.action" }> =>
      msg.type === "stage.action" && msg.action === "apply_fix",
  );
  await fixButton.click();
  const fixMsg = await fixPromise;
  expect(fixMsg).toMatchObject({
    type: "stage.action",
    screen_id: kyotoTimelineScreen.screen_id,
    action: "apply_fix",
    payload: {
      day_key: "day_1",
      slot_id: "slot_lunch",
    },
  });

  const undoPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "stage.action" }> =>
      msg.type === "stage.action" && msg.action === "undo",
  );
  await undoChip.getByRole("button", { name: "Undo" }).click();
  const undoMsg = await undoPromise;
  expect(undoMsg).toMatchObject({
    type: "stage.action",
    screen_id: kyotoTimelineScreen.screen_id,
    action: "undo",
  });

  // Undo chip automatically clears after ~5 seconds.
  await expect(undoChip).toBeHidden({ timeout: 7000 });

  // Tab switch sends switch_tab; stage.nav switches tab and shows then hides the echo pill.
  const switchTabPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "stage.action" }> =>
      msg.type === "stage.action" && msg.action === "switch_tab",
  );
  await page.getByRole("tab", { name: /Day 2/ }).click();
  const switchTabMsg = await switchTabPromise;
  expect(switchTabMsg).toMatchObject({
    type: "stage.action",
    screen_id: kyotoTimelineScreen.screen_id,
    action: "switch_tab",
    payload: { day_key: "day_2" },
  });

  server.send({
    type: "stage.nav",
    screen_id: kyotoTimelineScreen.screen_id,
    action: "switch_tab",
    target_id: "day_2",
    echo: "→ Day 2",
  });

  const navEcho = page.locator(".stage-nav-echo");
  await expect(navEcho).toHaveText("→ Day 2");
  await expect(page.getByText("Sagano Bamboo Grove")).toBeVisible();
  await expect(navEcho).toBeHidden({ timeout: 3500 });
});

test("5. confirm overlay: renders title and lines, sends confirm, and hides on close", async ({ page }) => {
  const server = await setupStage(page);
  server.send({ type: "stage.sync", active: kyotoTimelineScreen, recent: [] });

  server.send({
    type: "stage.overlay",
    overlay_id: "ov_kyoto_save",
    open: true,
    title: "Save Kyoto March draft?",
    summary: "Save this 4-day Kyoto itinerary as a draft trip.",
    lines: ["Basecamp: Okazaki", "Day 1: 6 stops with rain backups"],
    confirm_label: "Save draft",
  });

  const dialog = page.getByRole("dialog", { name: "Save Kyoto March draft?" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("Basecamp: Okazaki");
  await expect(dialog).toContainText("Day 1: 6 stops with rain backups");

  const confirmPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "stage.action" }> =>
      msg.type === "stage.action" && msg.action === "confirm",
  );
  await dialog.getByRole("button", { name: "Save draft" }).click();
  const confirmMsg = await confirmPromise;
  expect(confirmMsg).toMatchObject({
    type: "stage.action",
    screen_id: kyotoTimelineScreen.screen_id,
    action: "confirm",
    payload: { overlay_id: "ov_kyoto_save" },
  });

  server.send({
    type: "stage.overlay",
    overlay_id: "ov_kyoto_save",
    open: false,
    title: "",
    summary: "",
    lines: [],
    confirm_label: "",
  });
  await expect(dialog).toHaveCount(0);
});

test("6. keyboard fallback: empty state sends voice.text and pill renders voice.status and voice.transcript", async ({
  page,
}) => {
  const server = await setupStage(page);
  server.send({ type: "stage.sync", active: null, recent: [] });

  const input = page.getByLabel("Message Nexus");
  await expect(input).toBeVisible();

  const textPromise = server.waitForClient(
    (msg): msg is Extract<ClientMessage, { type: "voice.text" }> => msg.type === "voice.text",
  );
  await input.fill("Plan 4 days in Kyoto in late March");
  await page.getByRole("button", { name: "Send" }).click();

  const textMsg = await textPromise;
  expect(textMsg).toEqual({
    type: "voice.text",
    text: "Plan 4 days in Kyoto in late March",
  });
  await expect(input).toHaveValue("");

  server.send({
    type: "voice.status",
    state: "thinking",
    pill: "Finding quiet Kyoto neighbourhoods",
  });
  server.send({
    type: "voice.transcript",
    role: "user",
    text: "Plan 4 days in Kyoto in late March",
    final: true,
  });

  const pill = page.locator(".stage-voice-pill");
  await expect(pill).toHaveAttribute("data-voice-state", "thinking");
  await expect(pill).toContainText("Thinking");
  await expect(pill).toContainText("Finding quiet Kyoto neighbourhoods");
  await expect(pill.locator(".stage-voice-transcript")).toHaveText("Plan 4 days in Kyoto in late March");
});

test("7. phone viewport (390x844): moodboard renders 2 columns with no horizontal scroll and mic does not overlap rail", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const server = await setupStage(page);
  server.send({
    type: "stage.sync",
    active: kyotoMoodboardScreen,
    recent: [toSummary(kyotoComparisonScreen), toSummary(kyotoReaderScreen)],
  });

  const tiles = page.locator(".stage-moodboard-tile");
  await expect(tiles).toHaveCount(4);

  const tileBoxes = await Promise.all([0, 1, 2, 3].map((i) => tiles.nth(i).boundingBox()));
  for (const box of tileBoxes) expect(box).not.toBeNull();

  // 2 columns: tiles 0 & 1 on row 1, tiles 2 & 3 on row 2.
  expect(Math.abs(tileBoxes[0]!.y - tileBoxes[1]!.y)).toBeLessThan(4);
  expect(tileBoxes[1]!.x).toBeGreaterThan(tileBoxes[0]!.x + tileBoxes[0]!.width * 0.8);
  expect(tileBoxes[2]!.y).toBeGreaterThan(tileBoxes[0]!.y + tileBoxes[0]!.height * 0.8);
  expect(Math.abs(tileBoxes[2]!.y - tileBoxes[3]!.y)).toBeLessThan(4);
  expect(tileBoxes[3]!.x).toBeGreaterThan(tileBoxes[2]!.x + tileBoxes[2]!.width * 0.8);

  // No horizontal scroll at 390px viewport width.
  const scrollMetrics = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(scrollMetrics.scrollWidth).toBeLessThanOrEqual(scrollMetrics.clientWidth);

  // Voice/mic area must not intersect the Recent Screens rail or its controls.
  const voicePill = page.locator(".stage-voice-pill");
  const rail = page.getByRole("region", { name: "Recent screens" });
  const railToggle = rail.locator(".stage-rail-toggle");
  const firstRailCard = rail.locator(".stage-recent-card").first();

  await expect(voicePill).toBeVisible();
  await expect(rail).toBeVisible();

  const voiceBox = await voicePill.boundingBox();
  const railBox = await rail.boundingBox();
  const toggleBox = await railToggle.boundingBox();
  const cardBox = await firstRailCard.boundingBox();
  expect(voiceBox).not.toBeNull();
  expect(railBox).not.toBeNull();
  expect(toggleBox).not.toBeNull();
  expect(cardBox).not.toBeNull();

  expect(boxesIntersect(voiceBox!, railBox!)).toBe(false);
  expect(boxesIntersect(voiceBox!, toggleBox!)).toBe(false);
  expect(boxesIntersect(voiceBox!, cardBox!)).toBe(false);

  const micControl = page.locator(".stage-mic-wrap");
  if ((await micControl.count()) > 0) {
    const micBox = await micControl.boundingBox();
    expect(micBox).not.toBeNull();
    expect(boxesIntersect(micBox!, railBox!)).toBe(false);
    expect(boxesIntersect(micBox!, toggleBox!)).toBe(false);
    expect(boxesIntersect(micBox!, cardBox!)).toBe(false);
  }
});
