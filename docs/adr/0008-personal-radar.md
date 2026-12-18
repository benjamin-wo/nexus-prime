# Personal Radar starts with one exchange rate watch per trip

A traveler needs 50,000 yen and wants to spend at most S$450. A quote for JPY/SGD alone leaves the traveler doing arithmetic. A budget alone cannot say when the exchange rate is favorable. Nexus can answer the combined question without revealing the budget to a rate provider.

## Experience

In **Trips → Money → Exchange rate**, the owner enters both amounts. Saving requests an initial check. Today shows at most one matching trip, ordered by start date. Opening it shows the rate source, publication date, last check, estimated cost before fees and the owner's limit. The owner can edit or stop the watch there. It buys nothing and sends no messages. The landing page uses fixed example amounts.

## Data and timing

- Apply migration `0092` before starting the app. Existing trips start with no watch. The owner-only trip fields follow the existing export and deletion lifecycle. A currency change clears the target on trip edit. Finished trips stay silent.
- Background checks require the existing jobs runner, enabled by default in production. Every four hours it queues one check per distinct active currency pair, excluding demos. Demo users can still check when saving.
- The Frankfurter request carries the two currency codes and the UTC reference date. Jobs and shared cache entries contain no trip, user, goal or balance. Nexus evaluates the target locally using decimal arithmetic rounded to the home currency's minor unit. The rate service may return a previously published reference, including on weekends.
- Today reads the public observations in one database query. A check expires after eight hours. A publication older than four calendar days, a missing rate or an invalid observation suppresses the match. Opening Today never triggers a rate lookup for Radar.
- The trip panel reports the time Nexus checked its rate service. The publication date is the evidence of when the reference rate was set. Bank fees and retail spreads can change the actual price.

## Further experiments

Try weather against a family outing next. Ask only for a forecast for the relevant area and day, then compare it privately with the planned outdoor hours. Show one decision such as moving the picnic to the morning. Keep family names, health notes and calendar descriptions out of search queries. Give every future watch a source, an expiry, a way to stop it and a test for when to stay quiet.
