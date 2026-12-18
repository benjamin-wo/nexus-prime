"""Map between trip records and the domain, preserving owner-only financial fields."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Row, and_, case

from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.packing import from_rows
from nexus.domain.prep import from_rows as todos_from_rows
from nexus.domain.trips import DayWatch, GettingAround, RateWatch, Trip
from nexus.infra.db.stop_place_repository import stop_from_json, stop_json
from nexus.infra.db.tables import trips


def trip_from_row(row: Row[Any]) -> Trip:
    home = row.home_currency
    return Trip(
        id=row.id,
        user_id=UserId(row.user_id),
        destination=row.destination,
        start=row.start_on,
        end=row.end_on,
        currency=row.currency,
        budget=Money(row.budget, home) if row.budget is not None else None,
        companions=tuple(row.companions),
        set_aside=Money(row.set_aside, home) if row.set_aside is not None else None,
        planned={k: Money(Decimal(v), home) for k, v in row.planned.items()},
        created_at=row.created_at,
        updated_at=row.updated_at,
        notes=row.notes,
        day_labels={date.fromisoformat(k): v for k, v in (row.day_labels or {}).items()},
        photo_id=row.photo_id,
        photo_off=row.photo_off,
        packing=from_rows(row.packing),
        getting_around=GettingAround(row.getting_around),
        hop_modes={k: v for k, v in (row.hop_modes or {}).items() if isinstance(v, str)},
        stops=tuple(stop_from_json(r) for r in (row.stops or [])),
        split_evenly=row.split_evenly,
        not_split=tuple(UUID(i) for i in (row.not_split or [])),
        todos=todos_from_rows(row.todos),
        day_watch=DayWatch(row.watch_day, row.watch_city, row.family_start, row.family_end)
        if row.watch_day is not None
        else None,
        rate_watch=RateWatch(Money(row.watch_amount, row.currency), Money(row.watch_ceiling, home))
        if row.watch_amount is not None
        else None,
        prep_dismissed=tuple(k for k in (row.prep_dismissed or []) if isinstance(k, str)),
    )


def trip_values(trip: Trip, home: str) -> dict[str, Any]:
    return {
        "destination": trip.destination,
        "start_on": trip.start,
        "end_on": trip.end,
        "currency": trip.currency,
        "home_currency": home,
        "budget": trip.budget.amount if trip.budget else None,
        "set_aside": trip.set_aside.amount if trip.set_aside else None,
        "companions": list(trip.companions),
        "planned": {k: str(v.amount) for k, v in trip.planned.items()},
        "notes": trip.notes,
        "day_labels": {k.isoformat(): v for k, v in sorted(trip.day_labels.items())},
        "getting_around": trip.getting_around.value,
        "hop_modes": trip.hop_modes,
        "stops": [stop_json(s) for s in trip.stops],
        "updated_at": trip.updated_at,
    }


def trip_update_values(trip: Trip, home: str) -> dict[str, Any]:
    # Compare against the current row so an itinerary edit preserves concurrent
    # watch edits, but never reinterprets amounts after a currency change.
    still_visiting = trips.c.watch_day.between(trip.start, trip.end)
    same_pair = and_(trips.c.currency == trip.currency, trips.c.home_currency == home)
    return {
        **trip_values(trip, home),
        **{
            k: case((still_visiting, trips.c[k]))
            for k in ("watch_day", "watch_city", "family_start", "family_end")
        },
        "watch_amount": case((same_pair, trips.c.watch_amount)),
        "watch_ceiling": case((same_pair, trips.c.watch_ceiling)),
    }
