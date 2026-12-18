"""Private fields on trips. All are absent until the owner opts in."""

from typing import Any

from sqlalchemy import CheckConstraint, Column, Date, Numeric, Text, Time


def watch_columns(money: Numeric[Any]) -> tuple[Column[Any] | CheckConstraint, ...]:
    return (
        Column("watch_amount", money),
        Column("watch_ceiling", money),
        CheckConstraint(
            "(watch_amount IS NULL AND watch_ceiling IS NULL) OR "
            "(watch_amount IS NOT NULL AND watch_ceiling IS NOT NULL "
            "AND watch_amount > 0 AND watch_ceiling > 0)",
            name="rate_watch",
        ),
        Column("watch_day", Date),
        Column("watch_city", Text),
        Column("family_start", Time),
        Column("family_end", Time),
        CheckConstraint(
            "(family_start IS NULL AND family_end IS NULL OR "
            "family_start IS NOT NULL AND family_end IS NOT NULL AND family_start < family_end) "
            "AND (watch_day IS NOT NULL OR (watch_city IS NULL AND family_start IS NULL))",
            name="day_watch",
        ),
    )
