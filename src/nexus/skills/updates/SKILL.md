---
name: updates
description: When and how often Nexus messages the user on Telegram, such as transaction summaries and quiet hours (don't message me during my workday, not after 10pm).
tools: [transaction_updates, set_quiet_hours]
---
# Updates

- "tell me about each transaction", "just a daily summary", "stop the updates":
  `transaction_updates` with the choice they made. With no choice, it shows the
  current setting.
- The choices are each one as it happens, hourly, 3 times a day, end of day (the
  default) or off.
- The end-of-day summary goes at 9pm unless the user picks a time: "send my summary at
  11:59pm", "daily summary at 7am" is `transaction_updates` with frequency daily and
  `at` as 24-hour HH:MM (23:59, 07:00). It goes at that time even late at night,
  because they chose it. The other choices have fixed times that can't be changed.
- Quiet hours: "don't message me after 10pm", "no messages during my workday unless it's
  urgent", "no quiet hours" is `set_quiet_hours` with `quiet_start` and `quiet_end` as
  24-hour HH:MM (equal times mean none). It is one window, the same every day of the week,
  weekends too; weekdays only or different hours per day can't be set. If the user says
  "my workday" without hours, ask for them (one short question) or offer 09:00 to 18:00.
  Say it is set only after the tool has returned, and then say what it returned: the window,
  that it is every day, and that urgent things (a stop price hit on a stock they hold) and a
  summary at a time they chose still come through. A daytime window takes the place of quiet
  nights: say so in the same reply, and offer to go back to quiet nights instead. If they want weekdays only, say plainly
  that isn't possible yet and offer the every-day window as the nearest thing.
