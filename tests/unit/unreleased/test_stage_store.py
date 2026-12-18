"""InMemoryStageStore: the semantics PgStageStore shares (see tests/integration/
test_stage_isolation.py for the same rules against Postgres). Every name is made up."""

from datetime import UTC, datetime
from uuid import uuid4

from nexus.domain.ledger import UserId
from nexus.unreleased.stage.repository import InMemoryStageStore
from nexus.unreleased.stage.schemas import StageScreen, VoiceAnchor

ANN, BEN = UserId(uuid4()), UserId(uuid4())
WHEN = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def screen(screen_id: str, *, pinned: bool = False, title: str = "Kyoto") -> StageScreen:
    return StageScreen(
        screen_id=screen_id,
        template="visual_moodboard",
        title=title,
        glasses_chip="Kyoto areas",
        crumb="Moodboard",
        anchors=[VoiceAnchor(ref="#1", entity_type="area", entity_id="a1", label="Higashiyama")],
        payload={"layout": "2x2", "items": []},
        pinned=pinned,
        created_at=WHEN,
    )


async def test_an_empty_store_has_nothing() -> None:
    store = InMemoryStageStore()
    assert await store.active(ANN) is None
    assert await store.recent(ANN) == []
    assert await store.get(ANN, "s1") is None


async def test_saving_makes_the_screen_the_only_active_one() -> None:
    store = InMemoryStageStore()
    await store.save(ANN, screen("s1"))
    await store.save(ANN, screen("s2"))
    active = await store.active(ANN)
    assert active is not None and active.screen_id == "s2"
    assert await store.get(ANN, "s1") is not None  # still there, just not active


async def test_saving_inactive_leaves_the_active_one_alone() -> None:
    store = InMemoryStageStore()
    await store.save(ANN, screen("s1"))
    await store.save(ANN, screen("s2"), active=False)
    active = await store.active(ANN)
    assert active is not None and active.screen_id == "s1"
    await store.save(ANN, screen("s1", title="Kyoto, again"), active=False)  # a replace
    active = await store.active(ANN)
    assert active is not None and active.title == "Kyoto, again"


async def test_saving_again_replaces_the_screen() -> None:
    store = InMemoryStageStore()
    await store.save(ANN, screen("s1", title="Old"))
    await store.save(ANN, screen("s1", title="New"))
    got = await store.get(ANN, "s1")
    assert got is not None and got.title == "New"
    assert len(await store.recent(ANN)) == 1


async def test_dismiss_clears_active_but_keeps_it_in_recent() -> None:
    store = InMemoryStageStore()
    await store.save(ANN, screen("s1"))
    await store.dismiss(ANN, "s1")
    assert await store.active(ANN) is None
    assert [s.screen_id for s in await store.recent(ANN)] == ["s1"]
    await store.dismiss(ANN, "missing")  # nothing to do


async def test_recent_is_pinned_first_then_newest_first_and_limited() -> None:
    store = InMemoryStageStore()
    for name in ("s1", "s2", "s3", "s4"):
        await store.save(ANN, screen(name))
    assert await store.set_pinned(ANN, "s2", True)
    assert [s.screen_id for s in await store.recent(ANN)] == ["s2", "s4", "s3", "s1"]
    assert [s.screen_id for s in await store.recent(ANN, limit=2)] == ["s2", "s4"]
    await store.save(ANN, screen("s1", pinned=False))  # saving again makes it the newest
    assert [s.screen_id for s in await store.recent(ANN)][:2] == ["s2", "s1"]
    assert (await store.recent(ANN))[0].pinned is True


async def test_pinning_an_unknown_screen_says_so() -> None:
    store = InMemoryStageStore()
    assert await store.set_pinned(ANN, "nope", True) is False


async def test_one_user_never_sees_or_changes_another_users_screens() -> None:
    store = InMemoryStageStore()
    await store.save(ANN, screen("s1"))
    assert await store.active(BEN) is None
    assert await store.get(BEN, "s1") is None
    assert await store.recent(BEN) == []
    assert await store.set_pinned(BEN, "s1", True) is False
    await store.dismiss(BEN, "s1")
    assert (await store.active(ANN)) is not None
    await store.save(BEN, screen("s1", title="Ben's"))  # the same id, a different user
    ann = await store.get(ANN, "s1")
    assert ann is not None and ann.title == "Kyoto"


async def test_what_comes_back_is_a_copy() -> None:
    store = InMemoryStageStore()
    await store.save(ANN, screen("s1"))
    got = await store.get(ANN, "s1")
    assert got is not None
    got.payload["items"].append("changed")
    again = await store.get(ANN, "s1")
    assert again is not None and again.payload["items"] == []


async def test_events_are_kept_for_known_screens_only() -> None:
    store = InMemoryStageStore()
    await store.save(ANN, screen("s1"))
    await store.log_event(ANN, "s1", "glanced", 1200)
    await store.log_event(ANN, "gone", "glanced", None)
    await store.log_event(BEN, "s1", "opened", None)
    assert [(e.screen_id, e.event, e.dwell_ms) for e in store.events[ANN]] == [
        ("s1", "glanced", 1200)
    ]
    assert BEN not in store.events
