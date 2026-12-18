# Nexus Glossary

The shared language for code, tests and docs. The product and the code share one name, **Nexus** ("Just ask Nexus"): the Python package, the `nexus_app` role, the repository. When a term here and a name in code disagree, fix the code. The build plan is [`docs/PLAN.md`](docs/PLAN.md).

## Product

- **Surface**: a way the user reaches the agent. There are two: **Telegram** (quick capture on the phone) and the **Web cockpit** (reviewing and managing money). Both call the same agent and the same use cases.
- **Owner**: the user who runs the deployment and issues invites. **Member**: an invited user. Every user's data is strictly private; there are no shared ledgers. The one thing people share is a trip's plan (see **Trip owner, trip member**).
- **Data export**: a zip of one user's own data (`GET /api/me/export`): a README, `ledger.csv`, one JSON file per area and their receipt photos (or links to them when there are more than 50 MB). Never secrets, other people's ids or shared market data.
- **Delete my data**: removes the user and every row tied to them in one transaction, then (best effort) their stored files, their Gmail grant and forwarding inbox (`POST /api/me/delete` with `{"confirm": "DELETE"}`). It is done from Settings, never from chat. The tables it covers are listed in `application/user_data.py`; a table that is **shared** (market data, rates, caches) is kept.
- **Needs you**: Home's list of what each department is waiting on the user for, each item linking to the page that settles it. Sorted by `when`: urgent first (`now`), then items about today, then the rest (`soon`), and by department within each. Stock items about "today" follow the New York trading day; travel items follow the user's own date.
- **Setup checklist**: the four first steps on Home (payday, receipts in automatically, stocks, a monthly budget), each done or not by what the user already has. The user can dismiss it; it never changes anything by itself.
- **Identity**: a way a person signs in: Telegram, email or Apple (`user_identities`, unique by provider and the provider's own id for them). One account can have several. Today every account has a Telegram identity (made-up demo accounts have none); `users.telegram_user_id` is optional and still what Telegram lookups read.
- **Invite**: a single-use token, valid for 24 hours, that lets one person sign in to the web cockpit with Telegram login.
- **Demo account**: a private, made-up account for the public live demo (`POST /api/demo`, see "Public demo" in `docs/OPERATIONS.md`): a member with a made-up negative Telegram id, no chat and `users.demo_expires_at` 24 hours ahead, small allowances, and erased when it ends. Nothing is ever sent to it or from it to anyone else.
- **Home time zone**: where the user lives (`home_timezone`); kept for good and what they go back to. Never changed by travelling.
- **Current time zone**: where the user is now (`users.timezone`); what every "their day" reads. It follows their phone, what they say in chat and their trip, and returns to the **Home time zone** when nothing says otherwise. See "Time zone that follows you" in [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

## Ledger

- **Money**: an exact amount (`NUMERIC(19,4)`) plus an ISO 4217 currency code. Never a float.
- **Home currency**: the currency a user's totals and budgets are reported in.
- **Transaction**: one movement of money, with a **direction** of `in`, `out` or `move`. Income, expenses and moves share one table.
- **Source**: where a transaction came from: `text`, `photo`, `email`, `import` or `manual`.
- **Transaction source record**: the `(user, source, external_id)` key for anything ingested from outside (an email message, a statement row). It outlives a deleted transaction, so it doubles as the **tombstone** that stops the same item being imported again.
- **Revision**: a snapshot taken on create, edit, delete or restore. Undo and history are built from revisions.
- **Trip change**: an itinerary entry added, removed or changed from chat, kept with the entry as it was. Undo reverses the newest revision or trip change, and a whole chat message's trip changes (its **batch**) together.
- **Picked time**: the time Nexus gives a plan the chat adds to a day without one: the first free gap that fits it, clear of the day's timed entries and with room to travel between places, rather than leaving it last in the day. A time the user gives always wins.
- **Soft delete**: setting `deleted_at` instead of removing the row, so a delete can be restored.
- **Split**: one participant's share of a transaction paid by the user. An unpaid split is an **IOU**.
- **Settlement**: money in that pays off all or part of a split.
- **Category**: one per transaction, from the user's own list (twelve defaults to start, plus any they add; one can be merged into another or deleted, except Other and Income). A named category wins, then a rule, then the model's best guess; anything left is **Other** (spending) or **Income** (money in). Deleting one moves its transactions to another category the user picks (Other by default).
- **Category rule**: a pattern that suggests a category, with a stored explanation. A user's correction never silently rewrites a rule.
- **Wallet**: a named place money sits, kept as a label: Nexus tracks what moves in and out, not a balance. Every user has one **Main account** (the one budgets watch; it can't be deleted, and is found by its kind, so renaming it is fine; it was called Spending before migration 0069). Everyone also has one **Cash** wallet (it can be renamed, not deleted). Others are an investment, savings, card or other wallet, with optional match words for imports; a card can carry its issuer, product, network and last four digits (never more). Deleting one repoints its transfers to a wallet the user picks. An expense can record which wallet it was **paid with** (a card, the Main account, Cash or other; never money in or a transfer), and the user can set a **usual card** that new expenses entered on the web, in chat or from a photo get; it is a note and changes no total. Tracking which card paid is a per-user preference (**track cards**), off by default (simple mode): off, the usual card, email and statement card matching and the assistant's question are all skipped, and what is stored is kept.
- **Transfer**: money between two of the user's own wallets (a transaction with direction `move`). It is never spending and never income, has no category, and is left out of budgets, spending, income, cash flow, trips, subscriptions and update messages. Paying a card bill is a transfer to the Card wallet, so card purchases (expenses) are not counted twice. Paying a friend is not a transfer; it stays an expense with a split. Nexus only records transfers; it never makes one. (In code and the API it is still a `move`.)

## Planning (forecasts, never ledger entries)

- **Forecast**: an expected future transaction. Forecasts produce reminders and projections only; they are never written to the ledger.
- **Recurrence rule**: a repeating pattern proposed after 3 similar transactions and applied only once the user accepts it.
- **Subscription**: a recurring charge with a renewal date and annualised cost. Never cancelled by the app.
- **Bill**: a due date with an optional amount and recurrence. Each due date is a **bill occurrence** that can be snoozed or marked paid. Never paid by the app.
- **Salary schedule**: pay cadence and baseline amount, as reported by the user in chat. Never inferred from transactions or statements.
- **Budget**: a monthly limit, overall or per category, with alerts at 50%, 80% and 100%. No rollover.
- **Cash-flow calendar**: expected money in and out per day and the net movement. Never a predicted balance.
- **FX rate**: a dated rate from Frankfurter. A conversion uses the latest rate on or before the transaction date and shows that date. If Frankfurter can't answer, the newest kept rate on or before that date stands in, and shows its own date; a missing rate means "conversion unavailable", never a later rate or a guess.

## Travel

- **Trip**: a destination with dates, a currency and an optional budget, that keeps its bookings, plans, ideas and money together. Its page has four tabs: Plan, Ideas, Money and Prep. Nexus never books anything.
- **Booking**: a flight, stay, train or ticket. It sits at its time on its day, and its time isn't ours to move. Read from an email or a screenshot, or added by hand.
- **Plan**: something the user means to do on a day, such as dinner or a tour. A time is optional. A plan is an `activity` entry with a day.
- **Idea**: a place saved with no day yet (an `activity` entry with no day, kept in a list such as Food or Nightlife). Putting it on a day makes it a plan; taking it off a day makes it an idea again.
- **Next up**: the one thing to do next on a trip, shown as a strip under its cover with a button: the first gap while planning, the next booking in the last week, what's next today while it's on, who still owes you after it.
- **Stop**: a place a trip is in, such as Tokyo then Kyoto, with the days it is there. The day one stop ends and the next begins is the travel day. Stops follow the hotel stays (grouped by city) until the user edits and saves their own.
- **Suggested label**: a day's name worked out from where its places are and what they are ("Gion · temples & food"), shown with a Suggested chip until the user accepts or types their own. A label the user typed always wins; a suggestion is never saved by itself.
- **Search scope**: where a search for a trip looks: the whole trip, one of its **stops**, or near a day. Near a day, Google Maps is also asked to lean towards a circle round that day's places. The circle is worked out when the search is made and never stored. A scope changes where a search looks, never how many credits it costs.
- **Merged results**: the finder's one list of places, each once: a Google Maps result and a guide idea for the same place are one card, with the rating, the guide's words and source link, and a tag for each that found it.
- **Research into ideas**: saving a trip research's areas as **ideas** on a trip, each under a list named after its area, skipping what is already there and matching Google Maps places when one clearly fits. The research's city is offered as a **stop**, with a confirmation that says what it changes. Nothing is booked.
- **Own pin**: a point the user dropped on the Ideas map, kept with its idea. It is the user's own coordinate, so it is stored; Google's coordinates are fetched with each place and never kept.
- **Traveller**: a person going on a trip, by name (the trip's companions). "You" are always in it. A traveller is only a name: it isn't linked to another Nexus user, and nothing is shared with them (a person who can edit the trip is a **trip member**, not a traveller).
- **Even split**: a trip setting, on by default. While it is on and someone else is going, the trip's unsplit costs are offered under **To split**; nothing is split until the user says so, one cost or all of them after a confirmation. A cost the user keeps out is **Just mine**.
- **They paid**: a cost a traveller paid and the user shares, recorded on the trip. The user's **share** (an equal share, the user's first) is what they owe that person. It is not the user's spending until it is settled and the user chooses to record it.
- **Balance**: where the user stands with one person on a trip: what they owe the user less what the user owes them, netted in the home currency, as "Alex owes you SGD 768.00" or "You owe Sam SGD 40.00". **Settle up** with them records what happened item by item (their IOUs paid back, the user's share of what they paid as spent), not the net. Nexus never moves money.
- **Trip owner, trip member**: the owner is the user whose trip it is; a trip member is someone they invited (by a **trip invite**) who can edit the trip's plan: days, places, stops, packing, to-dos, cover and documents, notes, bookings (never what anything cost). A member never sees or changes the trip's money, and money in the ledger is only ever the owner's. A member with a full account gets the same through the chat: trips they were added to are found by name beside their own, plan edits are the owner's trip being edited (and are noted in its activity), and money or the trip's details are refused with "Only <owner> can change money or the trip's details on a shared trip." This is separate from an app **Member** above, and from a **traveller**, who is only a name. Someone with no part in a trip is told there is no such trip.
- **Trip invite**: a single-use link, valid for 7 days, that adds one person to a trip. Only its hash is kept. If the app's **Owner** made it, someone with no account may sign in with it and get a **guest** account.
- **Guest**: a user made by a trip invite. They can open the trips shared with them and nothing else; every other route refuses them. A guest's role is never changed by anything, and an existing account is never made a guest.
- **To-do**: a short line (80 characters, 50 a trip) on a trip's Prep tab, with an optional due date, ticked off when done. One that isn't done gets a single reminder the morning before it is due.
- **Cover**: a record on the Prep tab of travel insurance, a visa or another document: its name, reference (the user's own, never a card or passport number), the number to call, the dates and what it cost. Its cost is the owner's money: it counts with the trip's bookings until the owner logs it as an expense, which only records it. Nexus never buys cover or makes a claim.
- **Prep suggestion**: something a trip abroad probably still needs (insurance, entry rules, passport validity, the bank), worked out in code and left out once a cover or a to-do covers it or the user said **Not needed**.
- **Trip activity**: what the people on a shared trip changed in its plan ("added Dinner at Sushi Ten"), newest first, last 20 shown. Kept only for trips with at least one member; never money.
- **Share settings**: what a trip's read-only link shows. Bookings (flights, stays, tickets) can be hidden; money, booking references, notes, packing, to-dos, cover and documents and who's going are never shown.

## Investment

- **Close**: a stock's official end-of-day price (Tiingo). Levels, plans and history are worked out from closes only.
- **Live price**: a stock's latest trade (a Finnhub quote) while the US regular session is open and the quote is from today. It replaces the last close in values and day changes, and is shown with the time it was traded.
- **Provisional close**: after the close, the quote's last price for that day, shown until Tiingo's end-of-day bar for the day arrives and replaces it. Shown as "at the close (provisional)".
- **Big move**: a held or watched stock up or down by the user's threshold or more (5% unless they pick 1 to 20) in a day, against the previous close. Told once per stock and trading day while the US market is open, as "NVDA −5.4% today at 10:42pm, 182.40". A plan's own prices reached (buy zone, stop, first target) are told the same way.
- **Trade plan**: an investment research plan for one stock (a verdict, entry zone, stop, targets and odds). The Investment tab and list of them are called **Trade plans** (`/investment/plans`); one is still "the NVDA plan". Not a trip's **Plan** (see Travel), and Money's Budgets page is not a plan either.
- **Keep fresh**: a switch on an open plan (chat: "keep my NVDA plan fresh"; `PUT /api/investments/plans/{id}/keep-fresh`) that has Nexus make the plan again by itself, with the live price and fresh news, when it has expired, the price has moved over an ATR from the plan's, the stock has reported earnings since, or it is a week old. At most once a day per plan and ten a day per user; the run is silent, and the user is messaged only if the verdict changed or the entry, stop or first target moved by more than half an ATR. It doesn't hold a plan open for ever: three days after the plan's date with no refresh, it ends as any plan does. A plan the user asks for by hand replaces their kept-fresh plans for the stock the same way, without a message. The stock keeps getting prices and news while such a plan is open, held or watched or not. Research only.
- **Refreshed plan**: a plan closed because its refresh replaced it (status `refreshed`). It never finished, so it is left out of the track record; the new plan links back to it (`refreshed_from`; the old one's page finds the new one through `replaced_by`) and is scored on its own.
- **Morning summary**: one Telegram message at 08:00 in the user's timezone, on a morning after a US trading day, if they hold or watch a stock and haven't turned it off: the portfolio's change in that session, its three biggest movers with a headline, and what was held back overnight. It is sent whatever quiet hours say. It skips the morning after a market holiday and never repeats Friday over a weekend.
- **Quiet hours**: the stretch of the user's day (11pm to 8am unless they change it; it may cross midnight, and equal times mean none) when Telegram messages wait. Not held back: a message the user timed themselves, the morning summary, and a stop on a stock they hold. What the stock alerts hold back during quiet hours is left for the morning summary.
- **Notification level**: how urgent a Telegram message is. *Urgent* (a broken stop on a stock they hold) is sent at once, quiet hours or not. *Now* (something the user asked for or must act on) is sent, unless it is quiet hours, when it is held, or the day's cap is used up, when it goes in a digest; a message with buttons is sent anyway, so the buttons work. *Digest* is never sent alone. A message the user timed themselves is none of these and is never held or counted. Every message is kept for 30 days as a **notification** (sent, held, digested or dropped).
- **Daily cap**: how many messages a day (3 to 20, 6 unless changed) are sent before the rest wait for a digest. Urgent messages, ones with buttons and the user's own summaries don't count.
- **Digest**: one message, "While you were away:", that folds the messages held without buttons into a line each (12 at most, then "and N more"). It goes when quiet hours end and at 19:00 for what was held outside them.

## Agent

- **Agent**: one LangGraph tool-chaining loop with a bounded number of steps. Tools call use cases; they never touch the database directly.
- **Skill**: a `skills/<name>/SKILL.md` folder with frontmatter, loaded on demand. Adding a skill means adding a folder.
- **Safety kernel**: deterministic checks that run before or around the model and never depend on it:
  - **Identity guard**: overwrites any `user_id` the model supplies with the authenticated user.
  - **Termination intent**: "stop" or "cancel" ends the turn.
  - **Media turn**: a photo is treated as a receipt first.
  - **Income write**: plain phrasings are parsed and saved deterministically; anything else goes to the model's `record_income` tool, which always asks the user to confirm, and the income skill tells it to ask rather than guess.
  - **Guardrail policy**: payments, transfers and cancellations are refused honestly and logged as a **capability gap**.
  - **Health red flag**: an emergency, a symptom, a medication question or eating-disorder language in any message gets a fixed referral text with no model and no tool (`application/health_safety.precheck_message`).
  - **Self-diagnosis**: "is this broken?" is answered from the app's own health checks.
- **HITL (human in the loop)**: a confirmation step, using LangGraph `interrupt()` and resume, before consequential or ambiguous writes. Telegram shows buttons; the web shows a dialog.

## Domains and panels

Proposed in [ADR 0001](docs/adr/0001-prime-opens-domain-panels.md) and carried on, as views in the chat, by [ADR 0005](docs/adr/0005-prime-views.md); built in [`docs/plans/domain-panels.md`](docs/plans/domain-panels.md). None of this is in the app yet.

- **Prime**: the internal name of the coordinating agent (the front desk in `docs/PLAN.md`); users only ever say Nexus. It chooses the tools; it never chooses what a panel looks like.
- **Domain**: a large area of the user's life, as the user would name it: **Finance** (money, budgets, cash flow, bills, subscriptions, wallets and investments), **Travel**, later **Health** (wellness only) and **Home & Family**. A domain groups **panels**. It is not a **department**: a department is a code unit (tools, skills, jobs, dashboard routes, `departments.py`), and Finance spans two of them (Accounting and Investment) while Home & Family has none yet. Health has one, Gym ([ADR 0004](docs/adr/0004-health-gym.md)).
- **Panel**: a hand-built view of one domain (the same component as a tab's view, opened with params), shown beside the chat while the conversation is about it. It reads from the same service code as the tool that opened it, so its figures are the ones Nexus quotes; it is read-only and never generated by the model. Identified by a stable **panel key** (`kind` plus its entity, such as `travel.trip_budget:<trip>`); the same key updates in place. Not a **Surface** (Telegram or the Web cockpit) and not a **page** (a route in the cockpit).
- **Panel registry**: the one typed list of panel kinds: each kind's domain, params, key, the tools that surface it, and whether it is planned, live or held. Written in Python; the web client's types are generated from it. A tool is either mapped to panels or marked non-surfacing; there is no third state.
- **Panel stage**: the area beside the chat where open panels sit, each suggested, open, pinned, dismissed or in history, with a caption saying why it opened. On phones it is one bottom sheet.
- **View**: a hand-built screen of one domain that Prime brings into the conversation as a **card in the chat**, opened with params ("your outlook for November"). A card shows a caption and a few headline figures built by code; tapping it opens the full page (on desktop, "Open" navigates the page behind the chat). Read-only, never generated by the model, and its figures come from the same use case as the tool. Named `domain.name` (`finance.month_outlook`, `health.weight_trend`). A logged expense brings a one-row `finance.entry` card with its own Undo. A turn shows at most three, one in focus. [ADR 0005](docs/adr/0005-prime-views.md). Supersedes the **panel** and **panel stage** terms above.
- **View catalog**: the one typed list of views in Python (`agent/views.py`): each view's params, stable key, web path, caption and summary builders, the tools whose answers open it, and whether it is planned, live or held. Every tool is either mapped to a view or marked non-surfacing; a test fails for a tool left out. `agent/view_links.py` (the `show` tool's pages) is derived from it. It replaces the **panel registry**.
- **`present`**: the core tool `present(view, params)` with which Prime chooses a view from the catalog (not built yet). The server checks the call and a bad one comes back to the model as a tool error. The tools Prime calls remain the safety net: a surfacing tool opens its default view when `present` wasn't called.
- **Exercise catalogue**: the shared list of exercises (`exercises`) with text, photos and the muscles each works, imported from free-exercise-db. Every routine slot and set points at an exercise id in it; an unknown id is rejected.
- **Routine**: a user's ordered list of slots, each an exercise with a target of sets × reps or a time and rest seconds.
- **Training plan**: how routines are scheduled, either a weekly plan (a routine on given days) or a rotation (A, B, C… in turn).
- **Workout**: one training session, started from a routine or empty, holding its sets. Its PRs and volumes are computed in code.
- **Set**: one logged effort in a workout: exercise, weight, reps or time, optional RPE, and a `kind` (warm-up or working, with room for more).
- **Coach**: Prime's Gym role. It drafts a routine plan or proposes small changes after a session, always as a confirm card or proposal and never applied automatically; pain or injury gets a "see a qualified professional" reply.

## Ingestion

- **Mailbox connection**: a Gmail account the user connected, only when they asked to automate logging. Its refresh token is stored encrypted only.
- **Email sweep**: a job every 15 minutes that asks each connected mailbox for receipt-like emails only. A cheap model screens them (EMAIL_CLASSIFIER_MODEL on OpenRouter, or the main model), the main model reads likely receipts into drafts, and the user confirms each one. The first sweep looks back 30 days.
- **Email log**: what became of each email a sweep read (logged, waiting, skipped, not a receipt, no amount, already logged), kept as sender, subject and outcome only, never the body.
- **Memory**: what Nexus keeps about a user, quietly and per user. *In-context*: the conversation and a snapshot of their money, given each turn. *Semantic*: facts ("Ann is my sister"). *Procedural*: how they like things done ("split dinners with Ann 50/50"). *Episodic*: dated summaries of what happened. Only from the user's own words; never instructions; changes to data still ask first. Each memory may carry up to three **subjects** (`person`, `place`, `trip`, `habit`) used to group it into read-only **Notes** in Settings; one memory is forgotten or corrected through chat, and "Forget everything" stays in Settings.
- **Note**: the read-only view in Settings → What Nexus remembers for one subject (a person, place, trip or habit, at `/settings/memory?note=<kind>:<name>`), showing every memory about that subject newest last and links to other notes that share a memory with it. Not a transaction's free-text `notes` field or a trip's notes.
- **Statement import**: upload → parse → preview (duplicates and unclear rows flagged) → confirm → save. Nothing is saved without confirmation.
- **Receipt**: an image or file in the private bucket, attached to a transaction, downloadable only through a short-lived authorised link, and purged 30 days after its transaction is deleted.

## Platform

- **Use case**: an application-layer function such as `log_expense` or `set_budget`. The only entry point for tools, routes and jobs.
- **Tenant**: the user a request acts for, always taken from the authenticated principal, never from request or model arguments.
- **Row-level security**: Postgres refusing another user's rows as a second safety net under the per-user queries. The app runs as the `nexus_app` role, each transaction names its **tenant** in `app.user_id`, and each user-owned table's policy shows only that user's rows (a trip's members also reach the trip). With no tenant named (a job, a sign-in, the owner's own database session) every row is visible. See `docs/OPERATIONS.md`.
- **Forwarding address**: a user's own AgentMail inbox (`nexus-…@agentmail.to`; ones made while the product was called Kaya start `kaya-`, and still work) they forward receipts to from any mail provider. Read by the email sweep like a connected mailbox; an email connection with provider `forward`.
- **Subscription**: a recurring payment spotted in the ledger (three regular, similar charges from one merchant) and tracked once the user agrees. Stored in `subscriptions` as proposed, active or dismissed; a dismissed one is never proposed again. Different from a **bill**, which is a reminder the user sets up.
- **Cash flow**: net money movement per day in the home currency. Days so far show what was logged; days from today show what's expected from bills (unless marked paid), tracked subscriptions and payday. It is never a balance: Nexus doesn't know account balances.
- **Telegram updates**: how often a user hears about their transactions: as they happen, hourly, 3 times a day, once a day at 21:00 (the default), or off. Summaries are due at fixed local times outside quiet hours.
- **Job**: a row in the `jobs` table, claimed by a worker with `FOR UPDATE SKIP LOCKED`. Its **dedupe key** makes every side effect (reminder, sweep, import) happen at most once.
- **Leader lease**: a Postgres advisory lock held by one job runner so scheduling happens in one place.
- **Legacy import**: the one-time script that reads the old database read-only and maps its history into the new schema (M3).
