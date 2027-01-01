"""Health's weight-loss gates, applied to a space (ADR 0009, decision 7).

A space can hold a goal to lose body weight, body fat or waist size. Health refuses that goal for
anyone under 18, below a BMI of 18.5, with an unknown age or BMI, or with an eating-disorder
history. Here the same gates, with the same Health profile and weigh-ins, run on a space, whichever
way the target gets there: made from a request, added or changed by Prime or on the page, or put
back by Undo. The measure itself is always kept; only the loss target is left off, and the reason
comes back in Health's own words (``GATE_TEXT``).

Everything here uses the unit of work the caller already holds (a unit of work is used once), so
it never calls ``health_safety.check_targets``, which opens its own.

Health's own way with the unknown is followed: an unknown age or BMI blocks. A recent safety
check-in (``health_safety_events``, such as eating-disorder language in a message) counts as an
eating-disorder history here, as the user has told us as much. A gain or "keep it here" target is
not gated, as in Health.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import cast

from nexus.application.health_safety import CHECK_IN_REPEAT
from nexus.application.ports import UnitOfWork
from nexus.application.space_ports import SpaceUnitOfWork
from nexus.domain.errors import InvalidInput
from nexus.domain.health import SampleKind
from nexus.domain.health_safety import (
    Gate,
    Signal,
    bmi_of,
    safe_age,
    weight_loss_allowed,
)
from nexus.domain.health_texts import GATE_TEXT
from nexus.domain.ledger import UserId
from nexus.domain.space_body import (
    about_the_body,
    aims_to_lose,
    kg_of_latest,
    latest_result,
)
from nexus.domain.spaces import Item, ItemData, ItemId, MeasureData, ResultData, Space

STILL_TRACKED = "The measure can still be tracked without a target."


class BodyTargetRefused(InvalidInput):
    """A target to lose weight that Health's gates do not allow. The message is Health's own
    sentence, so a channel can show it as it is."""


@dataclass(frozen=True, slots=True)
class LeftOff:
    """A loss target left off a measure, and why (a ``ReasonCode`` value)."""

    label: str  # the measure's own label, for the page: never put in a refusal sentence
    reason: str

    @property
    def words(self) -> str:
        return GATE_TEXT.get(self.reason, GATE_TEXT["bmi_unknown"])


async def _recent_check_in(work: SpaceUnitOfWork, user_id: UserId, now: datetime) -> bool:
    for signal in Signal:
        last = await work.health.last_safety_event(user_id, signal.value)
        if last is not None and now - last < CHECK_IN_REPEAT:
            return True
    return False


async def gate(
    work: SpaceUnitOfWork, user_id: UserId, *, now: datetime, space_kg: Decimal | None
) -> Gate:
    """May this user have a weight-loss goal on a space? Health's gate, on Health's profile and
    weigh-ins; ``space_kg`` is a weight the space itself holds, and the lower of the two is the
    one used for the BMI (a weight typed into a page must not pass what Health would refuse)."""
    profile = await work.health.get_profile(user_id)
    sample = await work.health.latest_sample(user_id, SampleKind.WEIGHT, until=now)
    known = [kg for kg in (sample.weight_kg if sample else None, space_kg) if kg is not None]
    ed = bool(profile and profile.ed_history) or await _recent_check_in(work, user_id, now)
    return weight_loss_allowed(
        safe_age(profile.birth_year if profile else None, now.year),
        bmi_of(min(known) if known else None, profile.height_cm if profile else None),
        ed,
    )


async def screen(
    work: SpaceUnitOfWork,
    user_id: UserId,
    pairs: Sequence[tuple[ItemId, ItemData]],
    *,
    tracks_body: bool,
    now: datetime,
    only: frozenset[ItemId] | None = None,
) -> tuple[dict[ItemId, ItemData], tuple[LeftOff, ...]]:
    """The measures among ``pairs`` (an id and its data, results included) whose target aims to
    lose body weight, fat or size, when Health would refuse that goal: each comes back without its
    target, with the reason. Empty when everything may stand. ``only`` limits it to those ids."""
    results = [d for _, d in pairs if isinstance(d, ResultData)]
    health = await work.health.latest_sample(user_id, SampleKind.WEIGHT, until=now)
    health_kg = health.weight_kg if health else None
    aiming: list[tuple[ItemId, MeasureData, Decimal | None]] = []
    for ident, data in pairs:
        if not isinstance(data, MeasureData) or data.target is None:
            continue
        if only is not None and ident not in only:
            continue
        if not about_the_body(data, tracks_body=tracks_body):
            continue
        latest = latest_result(ident, results)
        if aims_to_lose(data, latest, health_kg):
            aiming.append((ident, data, kg_of_latest(data, latest)))
    if not aiming:
        return {}, ()
    known = [kg for _, _, kg in aiming if kg is not None]
    verdict = await gate(work, user_id, now=now, space_kg=min(known) if known else None)
    if verdict.allowed:
        return {}, ()
    reason = verdict.reason.value
    return (
        {ident: _without_target(data) for ident, data, _ in aiming},
        tuple(LeftOff(data.label, reason) for _, data, _ in aiming),
    )


def _without_target(data: MeasureData) -> MeasureData:
    return data.model_copy(update={"target": None})


async def screen_items(
    work: SpaceUnitOfWork,
    user_id: UserId,
    items: Sequence[Item],
    *,
    tracks_body: bool,
    now: datetime,
) -> tuple[list[Item], tuple[LeftOff, ...]]:
    """``items`` with every refused loss target taken off, and what was left off."""
    changed, held = await screen(
        work, user_id, [(i.id, i.data) for i in items], tracks_body=tracks_body, now=now
    )
    return [replace(i, data=changed.get(i.id, i.data)) for i in items], held


async def refuse_new_target(
    work: SpaceUnitOfWork,
    user_id: UserId,
    items: Sequence[Item],
    item_id: ItemId,
    data: ItemData,
    *,
    tracks_body: bool,
    now: datetime,
) -> None:
    """Refuse (``BodyTargetRefused``) an item about to be added or changed when it sets a target
    that aims to lose and Health would refuse that goal. ``item_id`` is the item's id (a new one
    for an add); ``items`` are the space's items now. A target that was already there and has not
    changed is left alone: it is on the page already, and the person may be changing something
    else."""
    if not isinstance(data, MeasureData) or data.target is None:
        return
    old = next((i for i in items if i.id == item_id), None)
    if old is not None and isinstance(old.data, MeasureData) and old.data.target == data.target:
        return
    pairs = [(i.id, i.data) for i in items if i.id != item_id] + [(item_id, data)]
    _, held = await screen(
        work, user_id, pairs, tracks_body=tracks_body, now=now, only=frozenset({item_id})
    )
    if held:
        raise BodyTargetRefused(f"{held[0].words} {STILL_TRACKED}")


async def restoring(
    work: SpaceUnitOfWork,
    user_id: UserId,
    items: Sequence[Item],
    put_back: Sequence[tuple[ItemId, ItemData]],
    *,
    tracks_body: bool,
    now: datetime,
) -> dict[ItemId, ItemData]:
    """What Undo puts back, with a refused loss target left off: ``put_back`` are the items it
    restores (an id and its data), ``items`` the space's items now. Everything else is restored
    as it was; the dict holds only the data that changed."""
    ids = frozenset(i for i, _ in put_back)
    pairs = [(i.id, i.data) for i in items if i.id not in ids] + list(put_back)
    changed, _ = await screen(work, user_id, pairs, tracks_body=tracks_body, now=now, only=ids)
    return changed


async def screen_draft(
    uow: UnitOfWork, user_id: UserId, space: Space, items: Sequence[Item], *, now: datetime
) -> tuple[list[Item], tuple[LeftOff, ...]]:
    """``screen_items`` for a draft being previewed, on its own unit of work."""
    work = cast(SpaceUnitOfWork, uow)
    async with work:
        return await screen_items(work, user_id, items, tracks_body=space.tracks_body, now=now)


def said(held: Sequence[LeftOff]) -> str:
    """What the user is told when a target was left off: Health's own words for each reason."""
    reasons = dict.fromkeys(h.words for h in held)
    return "I left the weight-loss target off, so it is made without it. " + " ".join(reasons)
