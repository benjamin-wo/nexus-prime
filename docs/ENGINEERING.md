# How Nexus is built

The product is introduced in the [README](../README.md). Running and configuring it is in [OPERATIONS.md](OPERATIONS.md).

## Architecture

<p align="center">
  <img src="diagrams/architecture.png" alt="Architecture: Telegram bot and web cockpit reach FastAPI channels; channels, agent and job runner call use cases; use cases use the domain and ports to Postgres and Frankfurter; the agent calls the LLM provider" width="720">
</p>

<sub>Source: [`diagrams/architecture.mmd`](diagrams/architecture.mmd). Regenerate with `npx @mermaid-js/mermaid-cli -i docs/diagrams/architecture.mmd -c docs/diagrams/mermaid-config.json -o docs/diagrams/architecture.png -s 2 -b white`.</sub>

The code follows a clean, layered architecture. `domain` holds pure rules with no I/O. `application` holds use cases that talk to storage only through ports. `infra` implements those ports. The agent, the channels and the job runner only ever call use cases. The tenant always comes from the authenticated principal: never from a request body, and never from the model's arguments.

## Engineering highlights

**Money is exact.**
- Amounts are `Decimal` in Python and `NUMERIC(19,4)` in Postgres, always stored with a currency, and currencies are never mixed.
- Splits allocate in minor units so they always sum back exactly.
- Foreign amounts convert at the rate published *on or before* the transaction's own local date. A later rate is never substituted, even if the provider returns one.

**Tenant isolation is enforced by the database.**
- Every child row references its parent by `(id, user_id)`, so Postgres itself rejects a cross-tenant link.
- Agent tools can't accept a `user_id`; any the model sends is dropped.
- Dedicated cross-tenant tests cover the ledger, IOUs, budgets, bills, salary, category rules, receipts, mailboxes and the web API, plus a test that the database itself rejects a cross-tenant link.

**The LLM is not trusted with the important parts.**
- A deterministic kernel runs before the model. It records plain income ("salary 5000", "Ann paid me back 20") exactly, handles stop/cancel, and refuses money movement ("transfer $500 to…") with a logged capability gap. Income worded any other way goes to the model, which records it only after the user confirms, and asks a short question first when the amount, kind or payer is unclear.
- Consequential tools pause the LangGraph run with `interrupt()` and wait for an explicit Confirm. The paused state is checkpointed in Postgres.
- Categorisation is explainable. Rules, not the model, file known merchants; each transaction records the rule that filed it, and a correction offers a rule change instead of making one.
- The model sits behind a provider-agnostic adapter with a fallback chain. A made-up tool name gets the nearest real tool back, an empty reply is retried once, and a turn cut short says what it already changed, with Undo.

**Background jobs run exactly once, with no leader.**
- A Postgres job queue claims work with `FOR UPDATE SKIP LOCKED` under a lease.
- Recurring work is keyed per time slot, so two app instances overlapping during a deploy can't double-send an alert.
- Retries back off exponentially.
- Messages respect quiet hours in each user's timezone, and each user's daily limit: urgent ones go at once, the rest wait for a morning or evening digest once the limit is reached.

**Security fails closed.**
- Telegram Login and Mini App signatures are verified with HMAC.
- Invite and session tokens are stored only as hashes.
- Writes need an origin check plus a CSRF token.
- A strict CSP allows embedding only by Telegram's web client.
- Mailbox refresh tokens are encrypted at rest (Fernet, with key rotation); connecting uses a hashed one-time link that names the account it joins, and a replayed callback connects nothing.
- Receipts sit in a private bucket and are only reachable through 5-minute presigned links, handed out after an ownership check.
- Missing configuration stops startup instead of falling back.
- The repo is public, so no secret ever touches it.

**It learns where it slips, without reading your chats.** The agent records anonymous signals: an Undo soon after a change, a reply that starts like a correction ("no, I meant…"), tool errors, made-up tools and turns that run out of steps. Each one carries tool names, error classes, counts and timings only, never message text, amounts or names. A weekly job turns them into one "Agent mistakes this week" ticket with the top problem spots and the eval areas they map to, and those become made-up eval cases.

**It knows what it costs.** Every model call is counted by day, person, feature and model: calls, tokens and the dollars OpenRouter reports, never what was said. The owner sees it under Settings → Model costs: this month so far and projected, a daily chart, and the split by feature, person and model, with the average cost per active person.

**Idempotent everywhere.** Telegram updates, imports, alerts, reminders and payday logging all carry dedupe keys. A redelivered webhook or a double-tapped button is a no-op.

**It replaced a live system without losing data.** A read-only importer migrated the previous bot's history and verified per-user totals. The webhook moved over by a written runbook, and the old database was kept as an archive.

## Tech stack

| Layer | Choices |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 (async Core, asyncpg), Pydantic v2, Alembic |
| Agent | LangGraph with a Postgres checkpointer, human-in-the-loop interrupts, skills loaded on demand, provider-agnostic LLM adapter |
| Frontend | React 19, TypeScript, Vite, TanStack Query, React Router |
| Data | PostgreSQL, with the job queue in the same database; receipts in a private S3-compatible bucket |
| Outside data | Frankfurter (FX), Tiingo (daily prices), Finnhub (news, earnings dates and live quotes), SerpApi and Tavily web search, with OpenRouter as fallback (trip research, ideas, chat lookups and plans' news articles, quarantined, cached), Wikivoyage (travel guides), Google Places and Routes (travel times), Wikipedia and Wikimedia Commons (destination photos), Open-Meteo (weather), OpenRouter speech-to-text (voice notes) |
| Channels | Telegram Bot API (webhook, inline buttons, Mini App), cookie sessions with CSRF |
| Quality | ruff, mypy `--strict`, pytest, Vitest, Playwright, GitHub Actions |
| Deploy | Docker Compose on one server behind Caddy; every merge to `main` that passes CI deploys, migrates on start, and rolls back the code if the app does not answer |

## Testing

Every change goes through the same CI: lint, format, strict type-checking, and three test suites.

- **More than 3,000 Python tests.**
  - Unit tests cover pure rules: money arithmetic, budget thresholds at exact boundaries, due dates across short months and leap years, and paydays across weekends.
  - Integration tests run against a real Postgres, with a fresh database per test built by the real migrations.
  - A schema test fails if the migrations drift from the table definitions.
- **Agent tests** use a scripted fake model, so conversations, confirmations and refusals are deterministic.
- **An evaluation set** of hundreds of made-up conversations (text, receipt photos, screenshots and recorded voice clips) scores the live model and candidates through OpenRouter: pass rate, speed and cost, including prompt-injection cases for anything read from email, images or the web. `--repeat N` runs each case several times and lists the flaky ones, and `compare` puts a branch next to main, so noise isn't mistaken for a regression.
- **Concurrency tests** race two job runners and assert each job runs exactly once.
- **Playwright journeys** run on desktop and phone viewports. They include a check that nothing overflows a 320px screen.
- **Vitest** covers the components, including a regression test for a React effect-cleanup crash found in production.

## Project layout

```
src/nexus/
  domain/        pure rules: money, ledger, budgets, bills, paydays, trips, holdings, levels, odds
  application/   use cases and ports, one module per area, plus the department registry and runs
  infra/         Postgres repositories and unit of work; clients for FX, prices, news, search,
                 Google Places, Wikipedia photos, weather, email and storage; the LLM factory
  agent/         kernel, LangGraph graph, tools, readers for receipts, screenshots and email
  channels/      Telegram webhook and client; web API, security, Mini App sign-in
  jobs/          job runner and handlers
  skills/        agent skills (expenses, budgets, bills, investments, trips, ...) as Markdown
  evals/         the model evaluation set and runner
web/             React cockpit, Vitest and Playwright tests
migrations/      Alembic revisions
tests/           unit and integration tests
docs/            build plan, operations guide, cutover runbook
```
