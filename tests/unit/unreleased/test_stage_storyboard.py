"""The demo's co-edit beat end to end on the fixture data: a clean Day 1, the late-lunch
conflict after moving Kiyomizu-dera above lunch, and the one-tap 12:45 fix sticking."""

from uuid import uuid4

from nexus.domain.ledger import UserId
from nexus.unreleased.stage import builders, feasibility


async def test_moving_kiyomizu_before_lunch_offers_1245_and_the_fix_sticks() -> None:
    src = builders.Sources(user_id=UserId(uuid4()))
    day = await builders.day_plan(src, "okazaki", 1, None, True)
    day, issues = await feasibility.check_day(day, None)
    assert issues == []

    kiyomizu = next(s for s in day.slots if "Kiyomizu" in s.title)
    lunch_index = next(i for i, s in enumerate(day.slots) if s.kind == "meal")
    moved, issues = await feasibility.check_day(
        feasibility.move_slot(day, kiyomizu.slot_id, lunch_index), None
    )
    assert [s.title for s in moved.slots][-2:] == [kiyomizu.title, moved.slots[-1].title]
    assert len(issues) == 1
    issue = issues[0]
    assert issue.kind == "transit_gap"
    assert "late for 12:00" in issue.message
    assert issue.suggested_start == "12:45"

    assert issue.suggested_start is not None
    fixed, issues = await feasibility.check_day(
        feasibility.apply_fix(moved, issue.slot_id, issue.suggested_start), None
    )
    assert issues == []
    assert next(s for s in fixed.slots if s.slot_id == issue.slot_id).start == "12:45"


async def test_every_basecamp_plan_starts_without_issues() -> None:
    """A fresh plan must not greet the user with amber pills: the only conflicts on screen
    should be ones the user's own edits create."""
    from nexus.unreleased.stage.schemas import ItineraryTimelinePayload

    for basecamp in ("okazaki", "higashiyama", "arashiyama", "nakagyo"):
        built = await builders.trip_plan(
            builders.Sources(user_id=UserId(uuid4())), basecamp, 4, None, True
        )
        checked = await feasibility.check_trip(
            ItineraryTimelinePayload.model_validate(built.payload), None
        )
        assert checked.issues == [], (basecamp, checked.issues)
