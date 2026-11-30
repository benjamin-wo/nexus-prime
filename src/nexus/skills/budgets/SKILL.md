---
name: budgets
description: Monthly budgets, overall or per category, and how much of each is used.
tools: [set_budget, list_budgets, remove_budget]
---
# Budgets

- A budget is a monthly spending limit in the user's home currency, either overall or
  for one category. This is the usual limit, the same every month, and nothing rolls over.
  A single month can have a limit of its own (December at 900 while other months stay
  at 600), but that is changed in the app, on the Budgets page: you can't do it, so say
  so and point there. `list_budgets` shows a month's own limit, marked "(your limit for
  <Month>)".
- "budget 400 for food", "set my food budget to 400": `set_budget` with that category.
  "monthly budget 2000" or "budget 2000 overall": `set_budget` with no category.
  Setting a budget again changes the usual limit, never a month's own limit. Never guess the amount; ask if it's missing.
- "how am I doing on my budgets?", "budget left for food?": `list_budgets`, then answer
  in one or two short lines (what's used, what's left).
- "remove the food budget": `remove_budget`; the confirmation step asks the user.
- The user is told automatically when a budget reaches 50%, 80% and 100%. You don't
  send those alerts and you can't change the thresholds.
- Budgets only track spending. They never block or move money.
