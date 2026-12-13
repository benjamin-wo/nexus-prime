<p align="center">
  <a href="https://nexus-prime.app"><img src="docs/screenshots/hero.png" alt="Nexus Prime on three phones: Today with this month's spending, a chat where Prime answers what's left after buying a camera, and a trip to Japan. Headline: Say what you need." width="100%"></a>
</p>

<h1 align="center">Nexus Prime</h1>

<p align="center">
  <b>The personal assistant that runs your money, trips, investments and health.</b><br>
  Talk to it on the web or in Telegram. It answers, keeps the records, and opens the right screen.
</p>

<p align="center">
  <a href="https://nexus-prime.app/demo"><b>Try the live demo</b></a> &nbsp;·&nbsp;
  <a href="https://nexus-prime.app">Website</a> &nbsp;·&nbsp;
  <a href="docs/ENGINEERING.md">How it's built</a>
</p>

<p align="center">
  <a href="https://github.com/benjamin-wo/nexus-prime/actions/workflows/ci.yml"><img src="https://github.com/benjamin-wo/nexus-prime/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
</p>

## Just say it

> **"Lunch at Maxwell 8.40"** and it's in your ledger.
>
> **"If I spend 500 on a camera, what's left this month?"** and you get a real number, with your bills and payday counted.
>
> **"Plan three days in Kyoto"** and the trip starts taking shape.

Type it, say it in a voice note, or send a photo of the receipt.

## One assistant, four apps

| App | What Prime takes care of |
|---|---|
| **Money** | Spending, budgets, bills, subscriptions and payday. Split a dinner, import a statement, or let receipts arrive from your email. |
| **Travel** | Days, places, bookings, packing and the trip's budget, planned together with the people coming along. |
| **Investments** | Your holdings and watchlist, price alerts, and researched trade plans with a track record. |
| **Health** | Meals from a photo, gym routines and records, and your weight trend. Only if you turn it on. |

They share one memory of you, so a question can cross them: *can I afford Japan in March?*

## Easy to talk to, strict about the facts

- **The sums are done in code.** Budgets, totals and forecasts are worked out from your records, not by the AI.
- **The big changes ask first.** Edits and deletes wait for your yes, and everyday entries can be undone.
- **It never moves your money.** Nexus doesn't pay, trade or book. It keeps track, reminds you and does the homework.
- **Your data is yours.** Export everything or delete it all from Settings. No ads.

## What's next

An iPhone app, and planning a trip out loud while the itinerary changes in front of you.

## For developers

Python, FastAPI and LangGraph on Postgres, with a React and TypeScript front end. More than 3,000 Python tests, plus an evaluation set that scores the live model on made-up conversations.

```bash
docker compose up -d db && cp .env.example .env   # then add your keys
uv sync && uv run alembic upgrade head
uv run uvicorn --factory nexus.main:create_app --reload
```

[Engineering](docs/ENGINEERING.md) · [Operations](docs/OPERATIONS.md) · [Security](docs/SECURITY.md) · [Evaluations](docs/EVALS.md) · [Design system](DESIGN.md) · [Decisions](docs/adr)

<sub>Screenshots use made-up data.</sub>
