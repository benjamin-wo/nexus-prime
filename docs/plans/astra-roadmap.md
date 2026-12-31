# Nexus Prime • The next 90 days and beyond

**Start with [the Claude Code handoff](astra-handoff.md).** Astra owns product planning, idea generation and prioritisation. Opus 5.5 implements an approved task in Claude Code. Benjamin owns scope, permissions and release decisions. This proposal extends [the original plan](../PLAN.md). It grants no permission to change production or start the backlog.

## The product promise

Nexus helps you decide what to do next by connecting your circumstances with changes in the world. An ordinary day should feel quiet. A busy one should make the most consequential decision obvious.

Imagine a parent who has an airport transfer before a family dinner. A weather report alone adds work. Nexus can compare the forecast window with the transfer and say **“Snow is forecast during your transfer. You have 25 minutes to spare before dinner.”** Offer **Compare routes**, the source, when Nexus checked and which dates it used. A forecast alone cannot establish a flight delay. When the weather clears, retire the suggestion. This is an illustrative scenario, not live data.

### Keep the interface small

| Surface | Job | Design constraint |
| --- | --- | --- |
| Today | What deserves attention now? | A short brief, at most one Radar item under [ADR 0008](../adr/0008-personal-radar.md), ordinary days with no alert. |
| Ask Prime | Ask a question or explore a decision | Reuse the [view catalog](../adr/0007-one-view-catalog-two-surfaces.md) and the figures used by the underlying pages. |
| Capture | Save a photo, message, file or voice note | Offer it in context and through chat. Keep the three mobile tabs. |
| Library | Find anything deliberately | Search and filter Money, Investments, Travel, Health, eventually Family, documents and preferences. Let people hide unused areas. |

Use [DESIGN.md](../../DESIGN.md). Keep specialist tools inside their area. A new data source earns space on Today only when it changes a decision.

## Starting point

Recheck against the current default branch before planning. At commit `e6f30fe`, money, investments, travel, shared trips, email and receipt capture, memory, web research, Today and Library already exist. The Telegram passes through [#373](https://github.com/benjamin-wo/nexus-prime/pull/373) are the baseline. Trip exchange rates and travel days already have Radar logic. Health already has consent, workout, food and weight flows. See [Gym](../adr/0004-health-gym.md) and [its browser tests](../../web/e2e/health.spec.ts). Check actual availability and flags separately from code presence.

## First 90 days

This is a proposed sequence, conditional on evidence and capacity. Each ID is a planning topic. Split each into small reviewable changes before coding. Dates are estimates, and passing an exit check matters more than meeting a date.

| Window | Priority and work | Evidence required to move on |
| --- | --- | --- |
| Weeks 1–2 | Q1 mobile regression coverage, Q2 operational reliability, Q3 onboarding | Critical journeys pass at phone widths. Storage behaviour is explicit. Real Telegram observations are recorded separately from simulations. |
| Weeks 3–4 | R1 shared evidence and context, R2 replay tests | A source outage, stale quote or revoked permission cannot produce a fresh recommendation. |
| Weeks 5–6 | R3 financial Radar, R4 travel and schedule conflicts | A relevant change produces one justified suggestion. Duplicates, stale data and quiet days produce none. |
| Weeks 7–8 | C1 capture preview, C2 memory controls | One input can yield several reviewed actions. Retry creates no duplicates. Revoked memory stops influencing answers. |
| Weeks 9–10 | F1 family permissions, F2 shared schedule | Two synthetic accounts can coordinate while private events, balances and health stay private. |
| Weeks 11–12 | M1 mobile beta if feasible, daily brief review | Test a signed build where available. Deep links, revocation and quiet hours work. Record missing hardware or store prerequisites. |
| Week 13 | Review the pilot and decide H1 readiness | Compare helpful decisions, errors and interruptions with baseline. Keep, revise or remove each experiment. |

## Eight workstreams

### 1. Quality and trust • 1–2 weeks initially

- **Q1** Start with the [bounded browser test](astra-handoff.md#q1-first-assignment). Then cover trip overflow and Add controls, budget comparisons, cash-flow tiles, chat keyboard, back and scroll restoration. Check slow loading, empty, error, dark/light and larger text. Use synthetic screenshots for visual review. Verify in real Telegram with permission before claiming device coverage.
- **Q2** Recheck open operational reports. Investigate receipt persistence [#341](https://github.com/benjamin-wo/nexus-prime/issues/341) first. Verify retention, retrieval and deletion with synthetic receipts. If storage is unavailable, communicate the limitation before upload. Turn confirmed mistakes from [#343](https://github.com/benjamin-wo/nexus-prime/issues/343) into anonymised [evals](../EVALS.md). Test missing news [#369](https://github.com/benjamin-wo/nexus-prime/issues/369) and market status [#374](https://github.com/benjamin-wo/nexus-prime/issues/374) as unknown with last successful check. Triage experimental voice [#366](https://github.com/benjamin-wo/nexus-prime/issues/366) separately. The ops job owns those issues. Avoid edits to their lifecycle.
- **Q3** Test whether a newcomer can reach a useful first result without setup across every domain. Try a sample trip or first expense, a clear exit from demo data and a coherent landing-to-signup experience. Explore Dreamina artwork with approved assets, accessible contrast and a fast fallback.

### 2. Personal Radar • 3–4 weeks initially

- **R1** Trace [trip rates](../../src/nexus/application/radar.py), [travel days](../../src/nexus/application/day_radar.py), current search tools and [the web API](../../src/nexus/channels/web/radar_api.py). Record which facts come from code, which from a provider and which are inferred. Extend the existing modular application only where a second case demonstrates reuse.
- **R2** Build deterministic replays with a fixed clock. Include competing watches, stale and conflicting reports, local midnight, different currencies, provider failure, a dismissed event, an expired trip and loss of access. Preserve the current priority rules unless an approved decision changes them.
- **R3** First new candidate — a shortfall before payday. Use existing cash-flow projections, confirmed bills and available funds. Show the first affected date, shortfall, assumptions and **Review bills**. Test split repayments, internal transfers, missing balances and a bill already paid. Suppress unsupported predictions. A public search is unnecessary here.
- **R4** Extend travel-day checks with verified transport changes and calendar overlap. Show source and time, offer alternatives, keep family details local. Ask before sending itinerary identifiers to a provider. Compare forecast risk with confirmed disruption. Never infer cancellation from weather.
- **Later experiments** include renewal price changes, document validity from official sources, opt-in price watches and investment thesis changes with dated sources. Test one at a time against the same interruption budget.

### 3. Capture and memory • 2–3 weeks for the first flow

**C1** Forward a synthetic booking. Match a trip, propose an itinerary item, expense, reminder and watch in one editable preview. Show duplicates, uncertain dates, currency and who can see each item. Confirm only selected changes. A cancellation writes nothing. A partial failure identifies completed items and safely retries the rest. Offer undo where reversible.

**C2** Give people a “What Nexus remembers” view with source, scope, expiry, edit, forget and pause controls. Start with an explicitly stated travel preference. Test correction and deletion through retrieval, cached summaries and scheduled jobs. Keep sensitive data out of general memory.

### 4. Family and everyday life • 3–4 weeks for a pilot

**F1** Define consent and visibility for owner, invited member and former member. Start with one shared event and optional free/busy availability. Enforce access in tools, API, jobs, notifications and caches. Test denial by default, invitation expiry and immediate revocation.

**F2** Answer “Can we visit Japan during the school holidays?” Compare two feasible windows using shared availability, official holiday dates, dated fares and an explicitly provided spending limit. Show unknowns and trade-offs. Hide private reasons for conflicts. Later consider chores, groceries, allowances, shared expenses, birthdays, insurance and document reminders.

### 5. Wellness • 3–4 weeks after consent and platform review

**H1** Audit the existing Gym, nutrition and weight experience, safety rules and hidden-number preferences. Pilot one optional read-only signal such as steps through Apple Health or Health Connect after native support. Test opt-out, duplicate imports, missing days, time zones and deletion. Sleep, activity, mood and energy can follow. Describe associations cautiously. Preserve fixed safety referrals. Exclude diagnosis and treatment. Medical records, medication features and family care require separate privacy and safety decisions.

### 6. Proactive assistance • 4–6 weeks after Radar proves useful

**A1** Advance one capability at a time through observe, recommend, prepare and execute. Pilot a recurring fare check with expiry and a stop button. Next try drafting a revised itinerary or calendar event. Show a preview and require explicit confirmation for external messages, purchases, bookings, transfers or sensitive disclosures. Scope any standing permission by action, recipient, limit and expiry. Test cancellation, duplicate delivery, audit history and revocation before execution.

### 7. Mobile • 4–8 weeks in parallel where capacity allows

**M1** Inspect the existing shell, [iOS proposal](../adr/0003-ios-app-shell.md) and [Android draft](https://github.com/benjamin-wo/nexus-prime/pull/339). Reconcile them before choosing dependencies. Test sign-in, camera, share sheet, push permissions, deep links and back navigation on a real device. Follow with biometric unlock, encrypted offline trip details, voice and a privacy-safe Today widget. Keep Telegram supported. Treat signing, developer accounts, closed testing, privacy declarations and store submission as separate owner decisions.

### 8. Commercial readiness • ongoing

**B1** Run a small opt-in pilot. Ask what people acted on, what surprised them and which interruptions they regretted. Track cost per helpful decision, reliability, support burden, accessibility, export/deletion and recovery drills before paid rollout. Explore willingness to pay only after repeat use. Defer advanced trading indicators, social feeds, gamification, autonomous transactions, 3D decoration and an agent marketplace.

## Engineering rules for the next decision

1. **Personal context.** Resolve only the facts needed for this question, with owner, scope, consent, source, effective time and expiry. Recheck access on read and delivery.
2. **World context.** Prefer authoritative APIs for prices, weather and schedules. Use search and page reading for gaps. Minimise queries, omit names and private records, treat retrieved text as untrusted evidence and cite publication and retrieval times. Budget calls, cache by permitted scope, set deadlines and back off on failure.
3. **Events.** Reuse existing jobs and application services. Trigger on relevant changes or bounded schedules. Deduplicate by user, watch and material change. Revalidate inputs before delivery.
4. **Decisions.** Code computes money, times and conflicts. Language models may summarise supported facts. Filter by consent, freshness and confidence before comparing urgency, consequences and time to act. Explain what changed, why now and one next action. Offer evidence, snooze, dismiss and stop. Expire resolved items.
5. **Permissions.** Separate reading, proposing, confirming and executing. Keep private data out of notifications and logs. Untrusted content cannot grant authority. Prefer reversible changes with explicit failure states.
6. **Evaluation.** Replay synthetic cases in CI. Pilot in silent mode before sending alerts. Compare with current behaviour, review missed events as well as false alarms, and provide a way to disable each experiment.

## How Astra evaluates ideas

Measure **useful decisions per weekly active user**. Count each distinct decision once when a person confirms it helped or completes the intended action and confirms the outcome. Divide by unique people using the product that week in the consenting cohort. Include active people who received no recommendations. Track views and clicks separately. Report sample sizes, muted watches, repeated alerts, missed important events, stale claims, corrections, time saved when volunteered and provider costs. Collect minimal metadata, never raw financial, family or health content. If a privacy boundary fails, stop the affected pilot and investigate.

Each week, bring Benjamin three ideas grounded in observed friction. Include one that removes a step or screen. Compare benefit, evidence, interruptions, privacy, cost and reversibility. Recommend one small experiment, its success signal and a reason to stop. Record decisions in a reviewed planning update with links to evidence. Leave the product quiet when no experiment earns its place.
