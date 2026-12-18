from datetime import UTC, datetime, time, timedelta
from uuid import uuid4

from nexus.application.day_radar import evidence
from nexus.domain.bookings import Booking, BookingDraft, BookingKind, Segment
from nexus.domain.day_radar import Forecast, decide
from nexus.domain.ledger import UserId
from nexus.domain.trips import DayWatch

LOCAL = datetime(2026, 10, 1, 8)
DAY = LOCAL.date()
NOW = LOCAL.replace(tzinfo=UTC)


def flight(minutes: int) -> Booking:
    lands = LOCAL + timedelta(hours=3)
    changes = lands + timedelta(minutes=minutes)
    legs = (
        Segment("XY10", "HND", "KIX", LOCAL, lands),
        Segment("XY12", "KIX", "SIN", changes, changes + timedelta(hours=7)),
    )
    draft = BookingDraft(BookingKind.FLIGHT, None, legs, None, None, None, None)
    return Booking(uuid4(), UserId(uuid4()), uuid4(), None, draft, None, None, NOW)


def test_connection_beats_rain_and_expires_after_departure() -> None:
    watch = DayWatch(DAY, "Osaka")
    rain = Forecast("Osaka", NOW, 79, 61)
    alert = decide(watch, [flight(35)], rain, LOCAL)
    assert alert and alert.kind == "travel_watch" and "35 min" in alert.text
    assert decide(watch, [flight(35)], None, LOCAL + timedelta(hours=5)) is None
    assert decide(watch, [flight(60)], None, LOCAL) is None


def test_storm_does_not_claim_a_cancellation() -> None:
    alert = decide(DayWatch(DAY, "Osaka"), [flight(100)], Forecast("Osaka", NOW, 85, 95), LOCAL)
    assert alert and alert.kind == "travel_watch" and "forecast" in alert.text
    assert "carrier" in alert.text and "cancel" not in alert.text


def test_family_window_edges_and_horizon_are_quiet() -> None:
    assert decide(DayWatch(DAY, None, time(7), time(8)), [flight(80)], None, LOCAL) is None
    assert decide(DayWatch(DAY, None, time(9), time(10)), [flight(80)], None, LOCAL)
    assert decide(DayWatch(DAY, "Kyoto"), [], Forecast("Kyoto", NOW, 59, None), LOCAL) is None
    assert (
        decide(
            DayWatch(DAY, "Kyoto"), [], Forecast("Kyoto", NOW, 99, 95), LOCAL - timedelta(days=3)
        )
        is None
    )


def test_public_evidence_expires_and_is_day_specific() -> None:
    data = {
        "checked": NOW.isoformat(),
        "place": "Kyoto",
        "days": {DAY.isoformat(): {"rain": 84, "code": 61}},
    }
    watch = DayWatch(DAY, "Kyoto")
    assert evidence(data, watch, NOW)
    assert evidence(data, watch, NOW + timedelta(hours=4)) is None
    assert evidence(data, watch, NOW - timedelta(seconds=1)) is None
    assert evidence(data, DayWatch(DAY + timedelta(days=1), "Kyoto"), NOW) is None
    assert evidence({**data, "days": {}}, watch, NOW) is None
