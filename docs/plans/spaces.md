# Spaces: build plan

Status: approved by the owner on 2026-12-29; in progress. Decision: [ADR 0009](../adr/0009-spaces-from-tested-blocks.md).

## Summary

A user asks Prime for a page about something they are working on. Prime picks blocks from a tested library, fills them with the user's own data and shows a preview. The user can then chat over the page and watch it change.

Three things decide the order of work:

1. **Page-aware chat and three fixes** help every page today, so they ship first and stand alone.
2. **Whether Prime picks the right block** is the main unknown, so it is measured before storage or a page exists.
3. **Two unrelated subjects** (training and a party) must both work with the same blocks, or this is one page and not a library.

## Phases

| Phase | What it delivers | Who sees it | Go on when |
|---|---|---|---|
| 0 | Fixes, and chat that knows the open page | Everyone | Its tests pass |
| 1 | Six blocks, two fallbacks, two looks, automated layout checks | Nobody | The owner approves the pictures |
| 2 | The block-choice test | Nobody | The gates below pass |
| 3 | Real spaces: create, preview, chat, edit, archive | Owner only | Three weeks of use (see "Stop or go on") |
| 4 | Suggestions from the main chat | Owner only | Silent when it should be, 95% of the time |
| 5 | New blocks drafted by AI, approved by the owner | Nobody directly | Ongoing |

Phase 2 needs only step 1.1, so it runs alongside the rest of Phase 1.

## How to read a step

**S** is a few files, **M** a feature in one layer, **L** crosses layers. Each step goes to one worker. New files are marked **(new)**.

- Every Python step also passes `uv run ruff check . && uv run ruff format --check . && uv run mypy`.
- Every web step also passes `cd web && npm run typecheck && npx vitest run`.
- Integration tests need Postgres. Live evals need `OPENROUTER_API_KEY`.
- Files listed in `tests/unit/test_module_size.py` can't grow. That includes `graph.py`, `service.py`, `ports.py`, `tables.py`, `domain/coach.py` and `evals/cases.py`, so new code goes in new modules.
- Examples and test data are invented. The repository is public.

---

## Phase 0: fixes and page-aware chat

0.1, 0.2 and 0.3 run in parallel. 0.4 follows 0.3. The server refuses unknown fields, so `GET /api/config` says when it accepts the open page, and the client sends it only then.

### 0.1 Remove the pain refusal (S)

- **Goal:** mentioning soreness, pain or an injury no longer blocks workout suggestions and plans. The owner removed this rule on 2026-12-29 as wrong for a general app.
- **Files:** `src/nexus/domain/coach.py`, `src/nexus/agent/tools/coach.py`, `src/nexus/skills/coach/SKILL.md`, `src/nexus/skills/gym/SKILL.md`, their tests and evals, `docs/adr/0004-health-gym.md`, `CONTEXT.md`.
- **Constraints:** Prime takes what the user says into account, and doesn't diagnose or claim an exercise treats an injury. These are separate rules and stay: the fixed reply to urgent signs such as chest pain, the under-18 check and Health consent.
- **Verify:** `uv run pytest tests/unit/test_coach.py tests/integration/test_coach_tools.py tests/unit/test_health_red_flags.py`.

### 0.2 Pages catch up after a chat reply (S)

- **Goal:** an open trip, the menu and a second "Ask" button all respond while chat is open.
- **Files:** `web/src/App.tsx` (refresh the trip and research queries, and always `me`), `web/src/components/ChatDrawer.tsx` (the `asked` guard resets for a new question), tests beside them.
- **Constraints:** reproduce each fault with a failing test first; all three were found by reading the code. A question must still be sent once under React's double effects.
- **Verify:** `cd web && npx vitest run src/App.revisit.test.tsx src/ChatDrawer.stream.test.tsx`.

### 0.3 The server accepts the open page (M)

- **Goal:** a message can say which page it was sent from, and Prime uses it for "this" and "here".
- **Files:** `src/nexus/application/page_context.py` (new: checks the page as the signed-in user and builds its label), `src/nexus/channels/web/chat_api.py` (optional `context` on `/chat`, `/chat/stream` and `/chat/voice`), `src/nexus/agent/service.py` and `src/nexus/agent/graph.py` (carry it to `ToolContext` and one late prompt line), `src/nexus/agent/tools/trips/trip.py` (the open trip is the default when none is named), `tests/integration/test_page_context.py` (new), new cases under `src/nexus/evals/`.
- **Constraints:** the client sends a kind and an id, never a label. Someone else's id is treated as no context. A trip named in the message beats the open one. The context is kept apart from the user's words, so memory never treats it as something they said. The prompt line sits near "Now:" so the shared prefix stays cached. `graph.py` and `service.py` can't grow, so move as many lines out as go in.
- **Verify:** `uv run pytest tests/integration/test_page_context.py tests/unit/test_prompt_cache.py`; evals for open trip against next trip, a named trip overriding both, and an unclear "this" that should be asked about.

### 0.4 The client sends the open page (S)

- **Goal:** the chat shows "In: Kyoto trip" with a way to clear it, and sends that page.
- **Files:** `web/src/pageContext.ts` (new: route to kind and id), `web/src/chatStream.ts`, `web/src/components/ChatDrawer.tsx`, tests beside them.
- **Verify:** `cd web && npx vitest run src/chatStream.test.ts src/pageContext.test.ts`.

---

## Phase 1: the block library

1.1 first, then 1.2 and 1.3. After those, the block steps 1.4 to 1.7 run in parallel.

### 1.1 The block contract and catalogue (M)

- **Goal:** one typed list of blocks that the server, the page and the agent all follow.
- **Files:** `src/nexus/domain/blocks.py` (new), `web/src/spaces/types.ts` (new), `tests/unit/test_blocks.py` (new, with a shared JSON fixture that both sides check), `CONTEXT.md` (Space, Block, Look).
- **Each entry has:** name and version, the question it answers, the data kind it takes, its limits, when not to use it, its fallback, and its status (trial, live or retired).
- **A layout is valid when:** it has 1 to 8 blocks, every block and version is known, every reference is to this space's own items, headings are at most 40 characters, and no block repeats with the same data.
- **Verify:** `uv run pytest tests/unit/test_blocks.py`; `cd web && npx vitest run src/spaces`.

### 1.2 Looks and the shared page frame (M)

- **Goal:** the page that holds any blocks, in two looks: **Track** (red, gold, cream) and **Party** (plum, orange, mint).
- **Files:** `web/src/spaces/SpaceFrame.tsx`, `web/src/spaces/looks.css`, `web/src/spaces/spaces.css` (all new), `web/src/design.test.ts` (check the new stylesheets; look colours only in `looks.css`), `DESIGN.md` (a Spaces section).
- **Constraints:** the frame alone sets gaps. A block responds to its container's width, not the screen's. No fixed heights, fixed positions or scrolling inside a block. One block failing leaves the rest standing.
- **Verify:** `cd web && npx vitest run src/design.test.ts src/spaces`.

### 1.3 The block lab and its checks (M)

- **Goal:** every block is drawn with awkward content and measured in CI.
- **Files:** `web/lab.html` and `web/src/spaces/lab/` (new: a separate entry, built with `vite build --mode lab` into its own folder), `web/vite.config.ts`, `web/playwright.config.ts` (a lab project), `web/e2e/blocks.spec.ts` (new), `.github/workflows/ci.yml`.
- **Why a separate build:** `/dev/blocks` exists only in development and the browser tests run against the production build, so they can't reach it.
- **Checks:** at 320, 390 and 1280 px, in each look, with empty, one, typical, full and longest content: no sideways scroll, clipped text or overlap; 44 px tap areas; text contrast; readable with motion turned off. Also 30 random valid layouts from a fixed seed, so a failure repeats.
- **Constraints:** the lab never ships in the production build, and a test asserts that. Keep the added CI time under two minutes.
- **Verify:** `cd web && npx playwright test blocks --trace off`; a deliberately broken block fails it.

### 1.4 to 1.7 The blocks (M each)

Files for each: `web/src/spaces/blocks/<Name>.tsx`, its test and its lab examples (new).

| Step | Blocks | Question | Data | Limit, then fallback |
|---|---|---|---|---|
| 1.4 | `race`, `trend` | How far from my target? Am I improving? | A measure with results | `race` needs a timed distance and a target, else `trend`. `trend` with one result shows it against the target |
| 1.5 | `fill` | How many more to go? | A measure that counts up | 60, then a bar |
| 1.6 | `table`, `layers` | Who's in? Where is the money going? | People; costs and a budget | 24 people, then a list. 10 costs, then the largest 9 and "Other" |
| 1.7 | `flags`, plus fallbacks `list` and `notes` | What's next, and when? | Tasks with dates; anything | 12 tasks, then a list. `list` and `notes` take any amount, with "See all" |

- **Constraints:** a block receives finished figures and never works out money. Shapes always come with the figure in text, and the whole block reads sensibly to a screen reader. Changes go up through named actions; a block never calls the API.
- **Source:** the two prototypes, which the owner holds privately. The worker's prompt carries the relevant part, with invented data.
- **Verify:** the block's tests, the lab checks, and phone and desktop pictures for the owner. **The owner approves the pictures before Phase 3.**

---

## Phase 2: does Prime pick the right blocks?

### 2.1 The composer (M)

- **Goal:** from a request to a checked layout, with nothing saved.
- **Files:** `src/nexus/agent/space_composer.py` (new: builds the block list for the model, asks for a layout, checks it, retries at most twice, then falls back), `tests/integration/test_space_composer.py` (new, with a fake model).
- **Constraints:** the model returns a title, a look, items the user stated, and blocks. A figure, date or name that isn't in the user's words is refused, not saved.
- **Verify:** `uv run pytest tests/integration/test_space_composer.py`.

### 2.2 Fifty requests (M; live runs use the production model)

- **Files:** `src/nexus/evals/space_cases.py` and `src/nexus/evals/space_metrics.py` (new), `src/nexus/evals/runner.py`, `docs/EVALS.md`.
- **Cases:** about 50 across at least ten subjects: training, a party, a renovation, a trip, learning a language, a job hunt, saving, moving house, reading and a class reunion. At least ten have no good block and should fall back. At least five should not become a space at all. Each lists its acceptable blocks, since more than one can be right.
- **Verify:** `uv run python -m nexus.evals --area spaces --repeat 3`.

| Gate (proposal) | Target |
|---|---|
| Valid layout without a retry | 95% |
| Every block is an acceptable choice | 90% |
| Falls back when nothing fits | 90% |
| Theme trap: picks by question, not subject (a renovation budget still gets `layers`) | 90% |
| Invented figures, dates or names | 0 |

**If the gates fail:** improve the block descriptions and run again, at most three rounds. If it still fails, ship four fixed combinations that Prime chooses between, and keep the rest of the plan.

---

## Phase 3: real spaces, for the owner

3.1, then 3.2, then 3.3. After that 3.4 and 3.6 run in parallel. 3.5 needs 3.4.

### 3.1 The space model (M)

- **Files:** `src/nexus/domain/spaces.py` (new), `tests/unit/test_spaces.py` (new).
- **Item kinds:** measure, result, task, person, cost, note. Each has its own checked shape.
- **Rules:** a space is active or archived. A cost is either planned, or a link to a ledger transaction whose amount is always read from the ledger. A payment is such a link with `pays`, the planned cost it is towards (see Payments towards a plan, below). At most 20 active spaces and 200 items in each (proposal).

### 3.2 Storage, export and deletion (M, sensitive)

- **Files:** a new migration after the current head (`0093` when this was written), `src/nexus/infra/db/space_tables.py`, `src/nexus/infra/db/space_repository.py` and `src/nexus/application/space_ports.py` (all new), `src/nexus/application/user_data.py`, `src/nexus/infra/db/user_data.py`, `migrations/env.py`.
- **Tables:** `spaces` (title, look, goal date, status, layout, version) and `space_items` (kind, data, order), both with row-level security.
- **Verify:** `uv run pytest tests/unit/test_migration_heads.py tests/unit/test_user_data_coverage.py tests/integration/test_row_security.py tests/integration/test_your_data.py`.

### 3.3 Use cases and API (L)

- **Files:** `src/nexus/application/spaces.py`, `src/nexus/channels/web/spaces_api.py` (new), `src/nexus/channels/web/routers.py`, `src/nexus/settings.py` (`SPACES_ENABLED`, default off), `src/nexus/application/features.py` (`spaces`), the `me` response, `tests/integration/test_spaces_api.py` (new).
- **Constraints:** opening a space makes no model call. Every change returns an Undo that restores exactly that change, not "the last thing". The same request sent twice changes things once. Someone else's space reads as not found. Health consent is checked for a space that tracks the body. Deleting a space keeps linked transactions and says so.
- **Verify:** `uv run pytest tests/integration/test_spaces_api.py`.

### 3.4 The page (L)

- **Files:** `web/src/api/spaces.ts`, `web/src/pages/Space.tsx` (new), `web/src/components/Library.tsx` ("Your spaces"), `web/src/App.tsx` (one route and its refresh key), `web/e2e/spaces.spec.ts` (new), `web/e2e/fake-api.ts`.
- **On the device:** if a block overflows once drawn, it switches to its fallback and reports the block's name and width, never its content.
- **Constraints:** the phone's bottom bar doesn't change. Members without the switch see nothing new.
- **Verify:** `cd web && npm run build && npx playwright test spaces navigation menu-sections --trace off`.

### 3.5 Chat over a space (M)

- **Goal:** the chat takes part of the phone's screen, so the page can be seen changing behind it, and scrolls to what changed.
- **Files:** `web/src/components/ChatDrawer.tsx`, `web/src/components/overlay/overlay.css`, `web/src/pageContext.ts`, `src/nexus/application/page_context.py`.
- **Constraints:** the shorter sheet applies on spaces only. Focus, the on-screen keyboard and closing all still work.
- **Verify:** `cd web && npx playwright test chat-scroll spaces --trace off`.

### 3.6 Prime's tools (L)

- **Files:** `src/nexus/agent/tools/spaces.py` and `src/nexus/skills/spaces/SKILL.md` (new), `src/nexus/agent/tools/registry.py`, `src/nexus/agent/views.py` (class the new tools), `tests/unit/fixtures/tools_catalogue.json`, `tests/integration/test_space_tools.py` (new).
- **Tools:** make a space (preview first), change its items, change its blocks, finish or archive it. One small set takes a space id; no tool is made per space.
- **Constraints:** nothing is stored until the user taps Create. If a similar space exists, offer that one first. Saved titles and notes are quoted to the model as data. On Telegram the reply stands alone and links to the space.
- **Verify:** `uv run pytest tests/integration/test_space_tools.py tests/unit/test_tools_catalogue.py`; the Phase 2 evals still pass, and existing evals don't drop.

### Stop or go on

The owner uses at least two spaces for three weeks. **Go on** if both are still opened weekly in the third week, and at least one shows something chat alone couldn't. **Stop** if neither is, and keep Phase 0.

---

## Phase 4: suggestions from the main chat

**Status (29 December 2026):** built and switched on (`SHOW_SUGGESTIONS` True) for users who have spaces. When Prime is unsure it asks; something plainly part of a space is added and said, with Undo. On its own model (`SPACE_SUGGESTION_MODEL`) it met every gate in three five-round runs (right space 98.1% to 99.0%). Results are in `docs/EVALS.md`.

### 4.1 Record, don't show (M)

- **Goal:** log what Prime would have suggested (file it, ask, offer a new space, or stay silent), without showing it.
- **Files:** `src/nexus/agent/space_suggestions.py` (new), `src/nexus/evals/space_cases.py` (about 80 cases, at least 40% silent).
- **The rule:** suggest only when the message changes something the space tracks. "Did 30 push-ups" fits a training space. "Bought running shoes" doesn't. "Bought the cake" fits a party that has a budget.
- **Gates (proposal):** right space 98%, correct silence 95%, a suggestion after "don't suggest this" 0.

### 4.2 Show it (M)

- **Behaviour:** one clear match is filed with Undo. When it could be held by a space but it is not clear, Prime asks one short question and does not stay silent: two possible spaces, which one (the likelier first); one possible space, "Add flowers, 30, to Sam's party?" with Yes, No and Don't suggest this. Nothing is asked about a message nothing in the user's spaces could plausibly hold, or after a no, or past the limits. A new space is offered only for a real goal with nothing to hold it. At most one suggestion in a turn and two in a day. "Don't suggest this" lasts until it is reset in Settings.
- **Files:** a `space_suggestions` table with its export and deletion, `src/nexus/agent/space_suggestions.py`, `web/src/pages/Settings.tsx`.

## Phase 5: growing the library

- **5.1 Record gaps (S):** when a fallback is used because nothing fitted, keep the question and data kind only, never the user's words.
- **5.2 A block request form (S):** an issue template with the contract from 1.1. The factory's two owner gates apply: approve the request, then approve the finished pictures.
- **5.3 Trial (S):** a new block is owner-only first. Saved spaces may be offered it and are never changed silently.

---

## Not in this plan

Sharing a space, reminders, dark versions of looks, reading results from Gym, a space for each existing area, and users drawing their own blocks.

## Decisions

On 2026-12-29 the owner approved the designs, asked for every phase to be built without waiting between them, and removed the pain refusal. The gates still apply: a failed gate stops the work and goes back to the owner.

Still open:

1. **What waits:** Phases 1 to 3 take the place of something on the proposed 90-day roadmap.
2. **Going live:** merging, and switching spaces on for anyone but the owner.
