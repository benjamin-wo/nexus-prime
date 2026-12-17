# 0007. One view catalog, two surfaces: cards in the chat and the Stage

- **Status:** Accepted for the internal cohort (owner only), 2026-12-12. Alpha and later cohorts are still proposed.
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

## Internal cohort: what was built (2026-12-12)

Built on branch `adr7/internal` (from `demo/unreleased-stage`), local only. The owner has the Stage on real trips; every other user's web app, `/api/me` (apart from the new `stage_enabled: false`), chat, cards and Telegram replies are as before.

- **Guardrail** (rule 1): `tests/unit/test_views_unchanged.py` snapshots every live ADR 0005 view (spec, params schema, captions, keys, summaries, the `view.show` frame), the `present` tool's schema and `PRESENT_RULE`, against `tests/unit/fixtures/views_golden.json` generated from main (`95d0141`). It passes on the branch and fails if a live view's text or shape changes.
- **Per-user switch** (rule 2): migration `0088` adds `user_features` (row-level security as in 0056; exported and erased with the user). `application/features.py` `feature_on(uow, global_on, user, feature)`: the global flag off means off for everyone without reading the table; otherwise the user's row decides and no row means off. The owner (the user with the admin Telegram id) is seeded on at Stage startup with `ON CONFLICT DO NOTHING`, so a row the owner turned off stays off; an owner who signs up after startup is seeded at the next start. The Stage socket closes 4404 and its HTTP routes answer 404 for users without the switch. `GET /api/me` (and the two login responses, which return the same model) carry `stage_enabled`; `/api/config` is unchanged.
- **Entry point** (open question answered by the owner): a "Stage" link in the chat drawer's header, drawn only when `stage_enabled` is true.
- **One catalog** (decision 1): `agent/view_capabilities.py` (`Surface`, `Capabilities`: surfaces, anchors, editable, checks, payload, template; defaults are ADR 0005) and `agent/stage_views.py` register `travel.areas`, `travel.compare_areas`, `travel.area_notes` and `travel.itinerary` with `surfaces={stage}` and a new `ViewStatus.STAGE`. Every card path (`present`'s description and checks, `surfaced`, the views API) filters to card views, so the model's card choices are unchanged; `present` with a Stage view gets the same error as an unknown view. Stage payload validation and anchors read the catalog; screens carry an optional `kind`. Known debt: the catalog imports the payload models from `unreleased/stage/schemas.py`; they move under `agent/` before alpha.
- **The itinerary on real data** (decisions 3, 4, 6): `trip_itinerary.py` builds the payload from a trip's dates, day labels and entries in `domain.itinerary` order (plans keep their real times and are pinned; untimed plans flow; hotels are a pinned 15:00 check-in; flights and trains show on departure and arrival days). Fast paths with no model call list and open the user's trips ("show my trips", "open my Osaka trip", "open trip 2") and switch days; the model gets `open_trip_itinerary` with trip names, never ids. Pointing ("#2", ordinals, stop names, meal words) resolves on the server; a turn that only points is answered from the screen with no model call, anything else still reaches the model. Edits change the screen (the draft) only, with undo and the feasibility check after each. Saving goes through the confirm sheet and always creates a **new** trip ("<destination> (Stage plan)") with the plans recreated through the Trips use cases; the original trip and its entries are only read, and a failed save removes what it made. Hotels, flights and trains are not copied into the new trip (copies would send their reminders twice) and nothing about money is copied. Only `travel.itinerary` declares `editable`; a test asserts no `finance.*`, `invest.*` or `health.*` view has edits, anchors, checks or the Stage surface.
- **Costs and privacy** (rules 6 and 8): Stage speech-to-text and text-to-speech are recorded in `model_costs` as `stage.stt` and `stage.tts` for the signed-in user (filler warm-up under no user; cached fillers cost nothing). Daily per-user caps `STAGE_STT_DAILY_CAP_USD` and `STAGE_TTS_DAILY_CAP_USD` (default $1 each, 0 turns that direction off): over the speech-to-text cap voice pauses with a message and typing still works; over the text-to-speech cap replies are text only. Caps are soft: costs are buffered, so calls in flight can overshoot. Stage screens and events moved from `NOT_EXPORTED` into Export all my data (`stage.json`) and are still erased with the user.
- **Kill switch** (rule 7): verified live. With `STAGE_DEMO_ENABLED=false` the owner's `stage_enabled` is false, the socket is refused, the routes answer 404 and the entry point is gone, while their `user_features` row stays on and the schema stays at 0088. Settings are read at startup, so the "reload" is restarting the API process with the changed variable; no migration is reversed.
- **Migrations:** the Stage tables are `0087` and `user_features` is `0088`. When rebasing onto a main that has PR #326's `0086`, set `0087`'s `down_revision` to `"0086"`.

### Live run (owner and a second account, local, made-up data)

As the owner: "Show my trips", "Open my Osaka trip" (pushed in about 35 ms with no model call), "What's the second stop?" (highlighted and answered from the screen in about 19 ms, no model call), "Move the Old Town walk to 4pm" (patched after about 1.4 s, but placed at 15:30: the model can only move a stop relative to others and said so), "Undo", "Drop the market lunch" (patched in about 50 ms), "Save this as Osaka plan" and Confirm. Result: a new trip "Osaka plan" with 4 plans; the original Osaka trip kept its 6 entries and its `updated_at`. As a member with web access: `stage_enabled` false, no Stage link, the socket refused, `/api/unreleased/stage/recent` 404. Telegram was not exercised live (the local server has no webhook); its replies are covered by the unchanged-views guardrail and the Telegram test suites.

### Checks

Unit tests (2701), mypy, ruff, tsc, the unchanged-views guardrail and the 14 Stage Playwright specs pass. Vitest has 11 date and locale formatting failures, the same on main. The integration suite has the same 12 failures and 36 errors on the branch as on main, and none of its own: setup errors in `test_views_api` (18) and `test_web_voice` (18), and failures in `test_health_foundation`, `test_serp_budget`, `test_shared_trips_security`, `test_telegram_webhook`, `test_views_api` (views off), `test_voice_notes`, `test_web_api` (research), `test_web_moves` (3), `test_web_voice` (no speech model) and `test_whereabouts`. Most read settings that a local `.env` supplies.

### Eval baseline (`python -m nexus.evals --area stage --repeat 3`)

119 made-up cases (63 pointing, 40 edits graded on the resulting itinerary, 16 fast paths), 357 runs. Model `deepseek/deepseek-v4.1-flash` via OpenRouter; text-to-speech `google/gemini-3.8-flash-lite-tts`.

| Figure | Result | Proposed gate | |
|---|---|---|---|
| Pointing accuracy | 92.1% | >= 95% | **missed** |
| Edit accuracy | 90.0% | >= 90% | met, no margin |
| Fast-path coverage (all turns) | 61.3% | none | |
| Time to highlight, in process | median 0.16 ms, p90 0.45 ms | < 200 ms | met |
| Time to first audio, all | median 662 ms, p90 2.56 s | < 1.5 s | met on the median |
| Time to first audio, synthesised first line | median 2.24 s, p90 3.09 s | | over 1.5 s on its own |

Read with care: the highlight figure is measured inside the server (the live socket round trip was about 19 ms); the first-audio median passes because half the turns open with a cached filler. The nine cases that failed every round:

- Pointing: "the hotel" lights nothing (labels say "Check in"); "move #2 before lunch" lights only #2; "breakfast" lights the lunch slot; on the moodboard and comparison, "what about #4" and "which is better, #1 or #2" light nothing (lock-on there needs a verb).
- Edits: three "apply the fix" phrasings fail because voice has no apply-fix tool (the fix is a tap today); "move Belem Tower to 2 pm" lands at 13:30 because the edit tool can't set an existing stop's start time.

The internal cohort's exit gate ("evals pass the gates in decision 7") is **not met yet**: pointing and synthesised first audio need work before alpha.

Update, 2026-12-13: `edit_day` can now move a stop to a time (`move.at`), and "move X to 4pm" runs without the model when the stop and the time are both clear. Edits alone were run again with two more time cases (42 cases, 3 rounds): **92.9%**, every move to a time correct. The three "apply the fix" phrasings still fail. Pointing and synthesised first audio were not run again.

### Changed from the draft

- The entry point is the chat drawer header link only (no Settings toggle yet; rows are set by hand).
- Stage-only views are kept out of cards by surface and a `stage` status rather than by a separate registry.
- `stage_enabled` also appears on the login responses (same model as `/api/me`).
- The kill switch is read when the app starts, not live. On the server that means recreating the container after editing `deploy/.env` (`docker compose up -d --no-deps app`); `docker compose restart` keeps the old value.
- Saving copies plans only, not bookings or costs.

### Before alpha

Pointing gaps above; an apply-fix and a set-time edit for voice; a synthesised first line under 1.5 s (or a filler on every turn); a way for the owner to set rows without SQL; the brain's history in Postgres; the consent text naming the speech providers; moving the Stage payload models under `agent/`; and a decision on copying bookings into a saved plan.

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

- ~~Is the Stage's entry point a button in the chat header, a Settings toggle, or both?~~ The chat header, for the internal cohort (owner, 2026-12-12). A Settings toggle comes with beta's opt-in.
- Should a saved plan copy the source trip's hotels, flights and trains (and their reminders)?
- At general release, does the Stage become the desktop home, as ADR 0006 proposed?
- If OpenRouter's realtime speech (for example Qwen realtime) becomes available, can it be used as the speech layer only, keeping Nexus's tools and confirm step (ADR 0006 decision 2)?
- Should trip members (not only owners) be able to edit a shared trip's itinerary on the Stage, and with what notifications?
