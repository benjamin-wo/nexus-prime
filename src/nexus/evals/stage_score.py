"""Grading one Stage turn against its case: pure, no model and no network.

Pointing is read off the highlight the brain sent (the first ``stage.target``). An edit is read
off the itinerary it left, never off what the model said: the open day's order, the new stops'
times, kinds and lengths, the times asked for, and every other day untouched. A fast path must
also have made no model call.
"""

from nexus.evals.stage_cases import EditCase, Expect, FastCase, PointCase, StageCase
from nexus.evals.stage_rig import Turn
from nexus.unreleased.stage.schemas import ItineraryDay, ItineraryTimelinePayload, StageScreen


def _itinerary(screen: StageScreen | None) -> ItineraryTimelinePayload | None:
    if screen is None or screen.template != "itinerary_timeline":
        return None
    return ItineraryTimelinePayload.model_validate(screen.payload)


def _day(itinerary: ItineraryTimelinePayload, key: str) -> ItineraryDay | None:
    return next((d for d in itinerary.days if d.key == key), None)


def _open_day(screen: StageScreen | None) -> ItineraryDay | None:
    itinerary = _itinerary(screen)
    return None if itinerary is None else _day(itinerary, itinerary.active_day)


def score_point(case: PointCase, turn: Turn) -> list[str]:
    """Empty when the first highlight lit exactly the wanted anchors, in the order spoken."""
    if turn.targeted == list(case.refs):
        return []
    return [f"lit {turn.targeted or 'nothing'}, wanted {list(case.refs) or 'nothing'}"]


def _order_failures(order: tuple[str, ...], before: ItineraryDay, after: ItineraryDay) -> list[str]:
    old = {s.slot_id for s in before.slots}
    titles = [s.title for s in after.slots]
    if len(after.slots) != len(order):
        return [f"day has {len(titles)} stops {titles}, wanted {len(order)}"]
    bad = []
    for want, slot in zip(order, after.slots, strict=True):
        if want == "*":
            if slot.slot_id in old:
                bad.append(f"wanted a new stop, found {slot.title!r}")
        elif slot.slot_id not in old or want.casefold() not in slot.title.casefold():
            bad.append(f"wanted {want!r}, found {slot.title!r}")
    return [f"order {titles}: " + "; ".join(bad)] if bad else []


def _added_failures(case: EditCase, before: ItineraryDay, after: ItineraryDay) -> list[str]:
    old = {s.slot_id for s in before.slots}
    new = sorted((s.start, s.kind, s.duration_min) for s in after.slots if s.slot_id not in old)
    wanted = sorted((a.start, a.kind, a.minutes) for a in case.adds)
    return [] if new == wanted else [f"new stops {new}, wanted {wanted}"]


def score_edit(case: EditCase, turn: Turn) -> list[str]:
    """Empty when the itinerary the turn left is the one the case wants."""
    before, after = _itinerary(turn.before), _itinerary(turn.after)
    if before is None or after is None:
        return ["no itinerary on screen after the turn"]
    key = f"day_{case.day}"
    old_day, new_day = _day(before, key), _day(after, key)
    if old_day is None or new_day is None:
        return [f"{key} is missing"]
    failures: list[str] = []
    if case.order is not None:
        failures += _order_failures(case.order, old_day, new_day)
        failures += _added_failures(case, old_day, new_day)
    elif len(new_day.slots) != len(old_day.slots):
        failures.append(f"{len(new_day.slots)} stops, wanted {len(old_day.slots)}")
    for fragment, start in case.starts:
        found = [s for s in new_day.slots if fragment.casefold() in s.title.casefold()]
        if len(found) != 1:
            failures.append(f"{len(found)} stops match {fragment!r}")
        elif found[0].start != start:
            failures.append(f"{found[0].title!r} starts {found[0].start}, wanted {start}")
    for other in before.days:
        now = _day(after, other.key)
        if other.key != key and (
            now is None
            or [(s.slot_id, s.start) for s in now.slots]
            != [(s.slot_id, s.start) for s in other.slots]
        ):
            failures.append(f"{other.key} changed")
    return failures


def _expect_failures(expect: Expect, turn: Turn) -> list[str]:
    failures: list[str] = []
    screen = turn.after
    itinerary = _itinerary(screen)
    if expect.template is not None and (screen is None or screen.template != expect.template):
        failures.append(f"template {screen.template if screen else None}, wanted {expect.template}")
    if expect.city is not None and (itinerary is None or expect.city not in itinerary.city):
        failures.append(f"city {itinerary.city if itinerary else None}, wanted {expect.city}")
    if expect.day is not None and (itinerary is None or itinerary.active_day != expect.day):
        failures.append(
            f"open day {itinerary.active_day if itinerary else None}, wanted {expect.day}"
        )
    if expect.nav is not None and expect.nav not in turn.navs():
        failures.append(f"no {expect.nav} nav (sent {turn.navs()})")
    if expect.overlay is not None and not any(expect.overlay in t for t in turn.overlays()):
        failures.append(f"no confirm sheet naming {expect.overlay!r} (opened {turn.overlays()})")
    if expect.spoken is not None and not any(expect.spoken in line for line in turn.said):
        failures.append(f"said {turn.said}, wanted {expect.spoken!r}")
    if expect.order is not None:
        day = _open_day(screen)
        titles = [s.title for s in day.slots] if day else []
        if len(titles) != len(expect.order) or any(
            w.casefold() not in t.casefold() for w, t in zip(expect.order, titles, strict=False)
        ):
            failures.append(f"order {titles}, wanted {list(expect.order)}")
    return failures


def score_fast(case: FastCase, turn: Turn) -> list[str]:
    """Empty when no model was called and what the user asked for happened."""
    failures = [f"{turn.model_calls} model call(s)"] if turn.model_calls else []
    return failures + _expect_failures(case.expect, turn)


def score(case: StageCase, turn: Turn) -> list[str]:
    if isinstance(case, PointCase):
        return score_point(case, turn)
    if isinstance(case, EditCase):
        return score_edit(case, turn)
    return score_fast(case, turn)
