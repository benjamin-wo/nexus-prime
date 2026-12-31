import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";

import { ApiError, type Me } from "../api";
import { newOpId, spacesApi, useSpace, useSpaceCache } from "../api/spaces";
import { LoadError } from "../components/LoadError";
import { Toast, type ToastAction } from "../components/Toast";
import { ButtonLink, Button, SkeletonRows } from "../components/ui";
import { useOnline } from "../outbox";
import { useRevealChangedBlock } from "../spaceChat";
import { SpaceFrame, type FrameBlock } from "../spaces/SpaceFrame";
import type { BlockAction } from "../spaces/types";
import { DrawBlock, Measured } from "./space/blocks";
import { Finish } from "./space/Finish";
import type { SpaceRequest } from "./space/fields";
import { ItemSheet, type ItemTarget, spaceCurrency } from "./space/ItemSheet";
import { fallbackBlock, goalLine, labelOf, unseenNote } from "./space/items";
import { PageSheet } from "./space/PageSheet";

import "./settings.css";
import "./space/space.css";

type Open = { id: number; item: ItemTarget } | { id: number; page: true };
type Say = { id: number; message: string; action?: ToastAction };

/**
 * `/spaces/:id` (ADR 0009, plan step 3.4): any space, drawn by the one shared frame. The server sends the finished
 * blocks; this page draws each with its component, hands what the person does up through `onAction`, and sends every
 * change to the server with a client `op_id` that stays the same when the same change is sent again. Each change says
 * what it did in the app's toast, with Undo.
 */
export function SpacePage({ me }: { me: Me }) {
  const { id = "" } = useParams();
  const detail = useSpace(id);
  const cache = useSpaceCache();
  const online = useOnline();
  const [sheet, setSheet] = useState<Open | null>(null);
  const [say, setSay] = useState<Say | null>(null);
  const [deleted, setDeleted] = useState<{ title: string; kept: number } | null>(null);
  // Blocks that did not fit their container and were swapped for a plain list, by position and name.
  const [fell, setFell] = useState<Record<string, true>>({});
  const counter = useRef(0);
  // The op_id of each change that has not gone through yet, by what the change is: sent again, it is the same one.
  const ops = useRef(new Map<string, string>());

  const next = () => (counter.current += 1);
  const toast = useCallback((message: string, action?: ToastAction) => setSay({ id: next(), message, action }), []);
  const closeToast = useCallback(() => setSay(null), []);
  // What "Save and add another" last saved: the sheet says it, and its toast (with Undo) waits until the sheet closes,
  // since it would lie over the fields being typed in.
  const held = useRef<{ message: string; action?: ToastAction } | null>(null);
  const closeSheet = useCallback(() => {
    setSheet(null);
    const last = held.current;
    held.current = null;
    if (last) toast(last.message, last.action);
  }, [toast]);
  // A sheet that opens takes the last toast with it: it would lie over the sheet's own fields.
  const opened = sheet?.id;
  useEffect(() => {
    if (opened !== undefined) setSay(null);
  }, [opened]);

  const space = detail.data;
  const gone = detail.error instanceof ApiError && detail.error.status === 404;
  const needsHealth = detail.error instanceof ApiError && detail.error.status === 403;

  const undo = useCallback(
    async (token: string) => {
      setSay(null);
      try {
        const done = await spacesApi.undo(token);
        // Null only when Undo took the space itself away: the page then says it is gone.
        if (done.space) cache.put(done.space);
        else {
          cache.forget(id);
          void cache.refetch(id);
        }
        toast("Undone.");
      } catch (e) {
        toast(e instanceof Error ? e.message : "Couldn't undo that.");
      }
    },
    [cache, toast, id],
  );

  /** Sends one change. Resolves to null when it was made, or to the sentence for the person when it was not.
   * `keepOpen` leaves the sheet open (Save and add another) instead of closing it as usual. */
  const submit = useCallback(
    async (request: SpaceRequest, opts?: { keepOpen?: boolean }): Promise<string | null> => {
      if (!online) return "You're offline. Try again when you're back online.";
      let opId = ops.current.get(request.key);
      if (!opId) {
        opId = newOpId();
        ops.current.set(request.key, opId);
      }
      try {
        const change = await request.send(opId);
        ops.current.delete(request.key);
        cache.put(change.space);
        const note = request.key.startsWith("add:") ? unseenNote(change.changed, change.space.blocks) : "";
        const message = request.message + note;
        const action = change.undo ? { label: "Undo", run: () => void undo(change.undo!.token) } : undefined;
        if (opts?.keepOpen) held.current = { message, action };
        else {
          held.current = null;
          setSheet(null);
          toast(message, action);
        }
        return null;
      } catch (e) {
        const status = e instanceof ApiError ? e.status : 0;
        // Only a change that may have gone through (no answer, or the server failing) is sent again as the same one.
        if (status !== 0 && status < 500) ops.current.delete(request.key);
        if (status === 409 && request.key.startsWith("patch:")) {
          void cache.refetch(id);
          return "This space changed somewhere else. It is up to date now, so try again.";
        }
        return e instanceof Error ? e.message : "Couldn't save that. Try again.";
      }
    },
    [online, cache, toast, undo, id],
  );

  /** A change made by a tap on the page itself: no sheet to say what went wrong, so the toast does, with Try again. */
  const quick = useCallback(
    async (request: SpaceRequest) => {
      const problem = await submit(request);
      if (problem) toast(problem, { label: "Try again", run: () => void quick(request) });
    },
    [submit, toast],
  );

  const onAction = useCallback(
    (action: BlockAction) => {
      if (!space) return;
      const item = space.items.find((i) => i.id === action.itemId);
      if (!item) return;
      if (action.name === "open_item") setSheet({ id: next(), item: { mode: "edit", itemId: item.id } });
      else if (action.name === "log_result") setSheet({ id: next(), item: { mode: "log", measureId: item.id } });
      else if (action.name === "quick_add") {
        if (item.data.kind !== "measure") return;
        const label = labelOf(item, space.items);
        // Each tap is its own change: a key that is different every time, so two fast taps make two results and
        // only a retry of the very same one (Try again, on the same request) reuses its op_id.
        void quick({
          key: `quick_add:${item.id}:${next()}`,
          message: `Logged 1 for ${label}.`,
          send: (opId) => spacesApi.addItem(space.id, opId, { kind: "result", measure_id: item.id, value: "1", on: space.today }),
        });
      } else if (item.data.kind === "task") {
        const done = action.done;
        const title = labelOf(item, space.items);
        void quick({
          key: `tick:${item.id}:${done}`,
          message: `${title} ${done ? "done" : "not done"}.`,
          send: (opId) => spacesApi.changeItem(space.id, opId, item.id, { done }),
        });
      }
    },
    [space, quick],
  );

  const blocks = useMemo<FrameBlock[]>(() => {
    if (!space) return [];
    const readOnly = space.status === "archived";
    return space.blocks.map((block, i) => {
      const key = `${i}:${block.block}`;
      const swapped = Boolean(fell[key]);
      const shown = swapped ? fallbackBlock(block, space.items) : block;
      return {
        id: key,
        heading: block.heading,
        content: (
          <Measured
            blockKey={key}
            watch={!swapped}
            onOverflow={(width) => {
              // Only the block's name and the width it did not fit leave here, never what it shows. There is no
              // client error reporting in the app yet, so the console is where it goes.
              console.warn("space block overflow", { block: block.block, width });
              setFell((was) => ({ ...was, [key]: true }));
            }}
          >
            <DrawBlock block={shown} look={space.look} onAction={readOnly ? undefined : onAction} />
          </Measured>
        ),
      };
    });
  }, [space, fell, onAction]);

  // After a chat reply that changed this space, the first block that is different scrolls into view (spaceChat.ts).
  useRevealChangedBlock(
    id,
    space?.blocks.map((block, i) => ({ key: `${i}:${block.block}`, signature: JSON.stringify(block) })),
  );

  // --- the states that are not the page ---
  if (deleted) {
    return (
      <section className="not-found" aria-labelledby="space-deleted">
        <h1 id="space-deleted">Deleted {deleted.title}</h1>
        <p className="muted">
          {deleted.kept > 0
            ? `${deleted.kept} linked ${deleted.kept === 1 ? "cost stays" : "costs stay"} in your ledger.`
            : "Nothing of it is left."}
        </p>
        <ButtonLink variant="primary" to="/app">
          Back to Home
        </ButtonLink>
      </section>
    );
  }
  if (detail.isLoading) {
    return (
      <section className="space-state" aria-label="Space">
        <h1 className="sr-only">Space</h1>
        <SkeletonRows rows={4} />
      </section>
    );
  }
  if (gone) {
    return (
      <section className="not-found" aria-labelledby="space-gone">
        <h1 id="space-gone">This space isn't here</h1>
        <p className="muted">It may have been deleted, or the link is old.</p>
        <ButtonLink variant="primary" to="/app">
          Back to Home
        </ButtonLink>
      </section>
    );
  }
  if (needsHealth) {
    return (
      <section className="not-found" aria-labelledby="space-health">
        <h1 id="space-health">This space needs Health</h1>
        <p className="muted">It tracks your body, so it stays closed until Health is on. Turn Health on, then open this space again.</p>
        <ButtonLink variant="primary" to="/health">
          Open Health
        </ButtonLink>
      </section>
    );
  }
  if (!space) {
    return (
      <section className="space-state" aria-label="Space">
        <h1 className="sr-only">Space</h1>
        <LoadError
          variant="page"
          message={online ? "Couldn't load this space." : "You're offline. This space opens when you're back online."}
          query={detail}
        />
      </section>
    );
  }

  const archived = space.status === "archived";
  const home = me.user.home_currency;
  const actions = archived ? (
    <>
      <span className="space-archived">Archived</span>
      <Button
        variant="primary"
        disabled={!online}
        onClick={() => void quick({ key: "restore", message: `Restored ${space.title}.`, send: (opId) => spacesApi.restore(space.id, opId) })}
      >
        Restore
      </Button>
      <Button aria-haspopup="dialog" onClick={() => setSheet({ id: next(), page: true })}>
        More
      </Button>
    </>
  ) : (
    <>
      <Button variant="primary" disabled={!online} onClick={() => setSheet({ id: next(), item: { mode: "add" } })}>
        Add
      </Button>
      <Button aria-haspopup="dialog" onClick={() => setSheet({ id: next(), page: true })}>
        More
      </Button>
    </>
  );

  return (
    <>
      <SpaceFrame
        pace={space.pace}
        finish={
          space.finish && !archived
            ? {
                state: space.finish.state,
                node: (
                  <Finish
                    finish={space.finish}
                    look={space.look}
                    disabled={!online}
                    onNewTarget={(itemId) => setSheet({ id: next(), item: { mode: "edit", itemId } })}
                    onAsk={() => setSheet({ id: next(), item: { mode: "add", kind: "note" } })}
                    onArchive={() => void quick({ key: "archive", message: `Archived ${space.title}.`, send: (opId) => spacesApi.archive(space.id, opId) })}
                  />
                ),
              }
            : null
        }
        look={space.look}
        title={space.title}
        goal={goalLine(space.goal_date, space.today)}
        goalDate={space.goal_date}
        today={space.today}
        blocks={blocks}
        actions={
          <>
            {actions}
            {!online && (
              <p className="space-offline" role="status">
                You're offline. Changes wait until you're back.
              </p>
            )}
          </>
        }
      />
      {sheet && "item" in sheet && (
        <ItemSheet key={sheet.id} space={space} target={sheet.item} home={home} onClose={closeSheet} submit={submit} />
      )}
      {sheet && "page" in sheet && (
        <PageSheet
          key={sheet.id}
          space={space}
          currency={spaceCurrency(space, home)}
          onClose={() => setSheet(null)}
          submit={submit}
          onDelete={async () => {
            if (!online) return "You're offline. Try again when you're back online.";
            try {
              const done = await spacesApi.remove(space.id);
              cache.forget(space.id);
              setSheet(null);
              setDeleted({ title: space.title, kept: done.linked_kept });
              return null;
            } catch (e) {
              return e instanceof Error ? e.message : "Couldn't delete it. Try again.";
            }
          }}
        />
      )}
      {say && <Toast key={say.id} message={say.message} action={say.action} onClose={closeToast} />}
    </>
  );
}
