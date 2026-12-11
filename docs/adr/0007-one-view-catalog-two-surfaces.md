# 0007. One view catalog, two surfaces: cards in the chat and the Stage

- **Status:** Proposed
- **Date:** 2026-12-12
- **Builds on:** [ADR 0005](0005-prime-views.md) (the view catalog, `present`, figures from code, eval-first) and [ADR 0006](0006-spoken-canvas.md) (the spoken part).
- **Amends:** ADR 0005 decision 3 ("views are read-only") for views that opt in to editing (decision 3 below). ADR 0006 decision 7 ("the canvas replaces the tabs") and decision 9 (spoken audio fetched per sentence over `POST /api/speech`), see decisions 2 and 5.
- **Evidence:** the unreleased Stage demo on branch `demo/unreleased-stage` (`src/nexus/unreleased/stage/`, `web/src/unreleased/stage/`, route `/unreleased/stage`, flag `STAGE_DEMO_ENABLED`), built from RFC v1.5 "Web-First Trip-Planning Vertical Slice".

## Context

Nexus now has two ways for Prime to put hand-built UI in front of the user, built separately:

- **The view catalog** (ADR 0005, live behind `VIEWS_ENABLED`). `agent/views.py` lists 12 views (10 live, 2 planned: `finance.transactions`, `finance.affordability`). Prime picks one with `present(view, params)` or a surfacing tool opens it; the chat stream sends `view.show`; the view is a **read-only card** in the chat with an Open button to its page. Evals gate view precision, recall and silence.
- **The Stage** (unreleased demo). A full-screen surface driven by voice over a WebSocket. Four templates (`visual_moodboard`, `side_by_side_comparison`, `deep_dive_reader`, `itinerary_timeline`) with typed payloads (`unreleased/stage/schemas.py`). What the catalog lacks, the Stage has:
  - **anchors**: addressable parts of a screen ("#2", "Lunch") that the user can point at by voice or tap;
  - **targeting**: the anchors a turn is about light up within ~30 ms, before any model call;
  - **edits**: `stage.patch` changes a screen in place, with **undo**, and a deterministic feasibility check runs on every itinerary edit;
  - **recall**: earlier screens sit in a Recent Screens rail and come back by voice ("go back to the comparison") without a refetch;
  - **spoken replies** streamed as audio frames on the same socket, with cached filler lines.

Both follow the same principle from ADR 0001: the model chooses among hand-built components and fills their params; it never generates UI, and figures come from code. But they have separate registries, wire formats and frontends, and every new view would have to be built twice. Most of the app (about 61 pages) has no view at all, and the screen the Stage is about, a trip's **itinerary**, is not in the catalog.

The owner's constraint for this ADR: **the new system must arrive without changing anything for current users** (web, the iOS shell, the Telegram bot and Mini App) until each user is moved over on purpose.

## Decision

1. **One catalog.** `agent/views.py` stays the single source of truth. The Stage templates become view kinds in it (`travel.areas`, `travel.compare_areas`, `travel.area_notes`, `travel.itinerary`), and the Stage's registry and template list are removed once they are. A view spec keeps everything ADR 0005 gives it and gains **optional capabilities**, all off by default:
   - `surfaces`: where it can appear, `card` (the chat, ADR 0005) and/or `stage`. Existing views are `card` only.
   - `anchors`: a code-built function from the view's data to its addressable parts (ref, entity type and id, label). Without it a view can't be pointed at.
   - `editable`: the edit operations the view accepts (for `travel.itinerary`: move, add, remove, apply fix), each a typed operation validated on the server like `present`'s params.
   - `checks`: deterministic checks run after every edit (the itinerary's feasibility check), whose issues travel with the view.

   **A view with none of these is exactly an ADR 0005 view.** The 10 live views are not touched.

2. **Two surfaces for one view.** A view renders as a **card** in the chat (ADR 0005, unchanged) or as a **Stage screen**: full-screen, with anchors, targeting, edits and the Recent Screens rail. The same React component draws both, with a `variant` prop; the same use case fills both. The Stage is **opt-in alongside the tabs**, not a replacement for them (this amends ADR 0006 decision 7). Whether it becomes the home screen is decided at general release, from the beta data.

3. **Edits, within limits.** ADR 0005's read-only rule is lifted only for views that declare `editable`, and only for **plans**: an itinerary draft, a day's order, a reset slot. Every edit is undoable for at least 5 seconds and kept in the screen's undo stack. **Money and health data stay read-only on every surface.** A write to them still goes through the chat's confirm step, as today. A plan becomes real data (a trip, itinerary entries) only through a **confirm sheet** (the Stage's `stage.overlay`), never directly from an edit.

4. **Pointing and targeting.** A turn's mentioned anchors ("#1 and #2", "this one", a stop's name) are resolved **on the server, before the model runs**, and highlighted at once. The model receives refs and labels, never ids, and a tool call with an unknown ref comes back as a tool error it can fix (the same rule as `present`'s params). Deterministic fast paths (undo, go back, show day N, recent screens, save) need no model call.

5. **Transport.** The chat keeps its stream (`step`, `view.show`, `replies`, `error`) with no changed events. The Stage keeps its own WebSocket (`/api/stage/ws` at alpha, today `/api/unreleased/stage/ws`), because pointing, targeting, edits and barge-in need both directions and low latency. Spoken audio for the Stage goes on that socket as ordered frames, sentence by sentence, with cached fillers; this amends ADR 0006 decision 9 for the Stage only. The chat's voice path stays as ADR 0006 has it. A view's wire shape (kind, params, payload, anchors) is one Pydantic model shared by both transports, so a view built once is valid on both.

6. **The itinerary first.** `travel.itinerary` is the first view with every capability, filled from a real trip's itinerary entries and places through the existing trips use cases, replacing the demo's Kyoto fixtures. It proves the design on real data before any other view takes on anchors or edits. Next in line are the two planned views (`finance.transactions`, `finance.affordability`) as cards, then anchors (read-only) on views users already ask about.

7. **Measured before it ships, as ADR 0005.** The eval harness gains cases for the new capabilities, each reported over `--repeat`:
   - **anchor resolution:** the right refs targeted for "#2", "the first two", "this one", a stop's name;
   - **edit accuracy:** the right operation and arguments for spoken edits ("move Kiyomizu-dera before lunch and add a 90-minute reset at 3");
   - **fast-path coverage:** share of turns answered with no model call;
   - **latency:** time to target, time to first screen change, time to first audio.

   ADR 0005's view gates must not drop on the existing cases with the new catalog loaded. Proposed new gates: anchor resolution at least 0.95, edit accuracy at least 0.90, median time to target under 200 ms, median time to first audio under 1.5 s.

## Introducing it without affecting current users

Nothing in this ADR may change what a current user sees, hears or stores until that user is moved over. The rules:

1. **Additive only.** No existing view kind, params model, event, endpoint or page changes shape. New spec fields are optional with defaults that mean "as today". New stream events are new names, never changed ones: the web client already ignores event types it doesn't know (`web/src/chatStream.ts`), so an older client keeps working. A test asserts that the 10 live views serialise byte-for-byte as before.

2. **Per-user switches, not only global ones.** Today's flags (`VIEWS_ENABLED`, `STAGE_DEMO_ENABLED`) are global. Add a small per-user feature table (`user_features`: user, feature, enabled, set_by, set_at; row-level security like other user tables) and one check, `feature_on(user, "stage")`, used by the socket, the HTTP routes and the client config. The global flag stays as the **kill switch**: off means off for everyone, whatever the table says. `GET /api/config` is served before sign-in, so it can't say this per user: the signed-in `GET /api/me` gains `stage_enabled` instead (the client reads `views_enabled` from config today and would read this one from `me`). The entry point to the Stage (a button in the chat header, a Settings toggle) is drawn only when it is true.

3. **Cohorts, each with its own exit gate.**

   | Stage | Who | How they get it | Gate to move on |
   |---|---|---|---|
   | **Internal** | The owner | `user_features` row set by hand | The itinerary runs on real trips; evals pass the gates in decision 7 |
   | **Alpha** | A named allow-list (5 to 20 users) | Rows set by the owner | Two weeks with no data-loss or wrong-figure incident; latency gates met in production; cost per active user within budget |
   | **Beta** | Anyone who opts in | "Try the new Stage" in Settings sets their own row; they can turn it off the same way | Opt-out rate and task completion acceptable; privacy items below done |
   | **General** | Everyone | Default on; Settings still turns it off | A separate decision on whether the Stage becomes the home screen |

   Demo accounts (`DEMO_ENABLED`) get the Stage from alpha, with their own lower spend cap, so the public demo can show it without touching real users.

4. **Plans stay apart from real data until confirmed.** In alpha a saved plan always creates a **new** trip through the confirm sheet; it never edits an existing trip. From beta, editing an existing trip's itinerary is allowed, every edit is undoable, and the trip's other members see changes through the trip's normal activity feed.

5. **Other channels stay as they are.** The Telegram bot's replies don't change; the Mini App and the iOS shell (ADR 0003) load the same web app and show the Stage entry only when `stage_enabled` is true for that user. The native bridge is unchanged.

6. **Separate storage and costs.** Stage screens and events stay in their own tables (`stage_screens`, `stage_events`, migration `0087`, renumbered so it follows `claude/food-ai-first`'s `0086`; its `down_revision` moves to `0086` when that lands). Speech-to-text and text-to-speech join `costs` as their own features with daily per-user caps (ADR 0006 decision 11), so Stage use can't eat into anyone's other allowances.

7. **Rollback is a switch.** Turning the global flag off closes Stage sockets (code 4404), hides the entry point and leaves every user on today's app; stored screens are kept for when it comes back. A user's own switch does the same for that user. No migration has to be reversed to roll back.

8. **Before beta, privacy and production gaps are closed:**
   - Stage screens join **Export all my data** (today they are only in `NOT_EXPORTED` and **Delete my data**).
   - The consent and privacy text names the speech providers (OpenRouter, and Google for text-to-speech).
   - The brain's conversation history moves from process memory to Postgres, so it survives deploys and works with more than one server.
   - Telemetry records kinds, refs and timings, never params, transcripts or audio, as ADR 0005 and 0006 require.

## Consequences

- **Good:** one list of views, one set of eval gates, one component per view for both surfaces. The Stage's strengths (pointing, edits, undo, recall, speech) become capabilities any view can take on when it needs them, not a second product.
- **Current users are unaffected by construction:** additive changes, a per-user switch with a global kill switch, separate tables, and a byte-for-byte test on the live views.
- **More to build per view** that wants the Stage: an anchors function, typed edit operations, checks, eval cases. Most views won't need them; cards stay as cheap as they are today.
- **A per-user feature table** is new infrastructure; it will be reused for any later staged rollout.
- **Two transports to maintain** (the chat stream and the Stage socket). Accepted: their needs differ, and the shared view model keeps them from drifting.
- **The demo's scripted parts must go.** The Kyoto fixtures, hand-timed day templates and the rules the demo uses where the model was unreliable are replaced by live data and measured model routing before alpha ends; the rules stay only where the evals show they are better.

## Alternatives considered

- **Keep the Stage as a separate product.** Fastest to ship, but every view is built twice and the eval gates split. Rejected.
- **Fold the Stage into chat cards only.** Cards can't support pointing, in-place edits or a rail without becoming the Stage anyway; a phone card has no room for an itinerary editor.
- **Replace the tabs with the Stage at once (ADR 0006 decision 7).** Would change every user's app on day one. Rejected by the owner's constraint.
- **Global flag only, as `VIEWS_ENABLED` did.** Simple, but all-or-nothing: no allow-list, no opt-in, no per-user rollback.
- **Model-generated UI (A2UI-style component trees from the model).** Rejected again for the reasons in ADR 0001: slow, untrusted for money, hard to test. Nexus keeps the A2UI idea of the agent driving the screen with hand-built components and typed params.

## Open questions

- Is the Stage's entry point a button in the chat header, a Settings toggle, or both?
- At general release, does the Stage become the desktop home, as ADR 0006 proposed?
- If OpenRouter's realtime speech (for example Qwen realtime) becomes available, can it be used as the speech layer only, keeping Nexus's tools and confirm step (ADR 0006 decision 2)?
- Should trip members (not only owners) be able to edit a shared trip's itinerary on the Stage, and with what notifications?
