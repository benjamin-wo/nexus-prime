"""What the Undo buttons of single changes do, each for the one change it names and nothing
else: a meal, a food correction, a weigh-in, a profile change. (The shared Undo under a reply
is ``application.undo.undo_scope``.)"""

from datetime import datetime
from uuid import UUID

from nexus.application import health as health_cases
from nexus.application import nutrition as nutrition_cases
from nexus.application import undo as undo_cases
from nexus.application import undo_scope
from nexus.application import user_foods as user_foods_cases
from nexus.application.ports import UnitOfWork
from nexus.domain.errors import NexusError, NotFound
from nexus.domain.ledger import UserId
from nexus.domain.phrases import Phrase, phrase
from nexus.domain.voice import VoiceSettings

UNKNOWN = "I don't know that button."


async def meal(uow: UnitOfWork, actor: UserId, meal_id: str, now: datetime) -> str:
    """Remove the one meal a meal's Undo button names, and nothing else."""
    try:
        found = UUID(meal_id)
    except ValueError:
        return UNKNOWN
    try:
        await nutrition_cases.delete_meal(uow, actor, found)
    except NotFound:
        return "That meal is already gone."
    return "Removed."


async def food_fix(uow: UnitOfWork, actor: UserId, token: str, now: datetime) -> str:
    """Put a food back as it was before the correction the button names, and forget the dish
    it taught Nexus (or put the old one back)."""
    if await user_foods_cases.undo_correction(uow, actor, token, now=now):
        return "Put it back as it was."
    return "That's too old to undo here. You can change your meal in Health."


async def weight(uow: UnitOfWork, actor: UserId, sample_id: str, now: datetime) -> str:
    """Remove the one weigh-in a weight's Undo button names, and nothing else."""
    try:
        found = UUID(sample_id)
    except ValueError:
        return UNKNOWN
    try:
        await health_cases.delete_sample(uow, actor, found, now=now)
    except NotFound:
        return "That weigh-in is already gone."
    return "Removed."


async def profile(uow: UnitOfWork, actor: UserId, token: str, now: datetime) -> str:
    """Put the profile back as it was before the change the button names."""
    if await health_cases.undo_profile(uow, actor, token, now=now):
        return "Put your profile back."
    return "That's too old to undo here. You can change your profile in Health."


HANDLERS = {
    "meal:undo:": meal,
    "food:fix-undo:": food_fix,
    "weight:undo:": weight,
    "profile:undo:": profile,
}


async def pressed(uow: UnitOfWork, actor: UserId, data: str, now: datetime) -> str | None:
    """What a tap on one of these buttons says; None when ``data`` is not one of them."""
    for prefix, undo in HANDLERS.items():
        if data.startswith(prefix):
            return await undo(uow, actor, data.removeprefix(prefix), now)
    return None


STALE = (
    "That Undo is from an older message and can't tell which change it was for, so I haven't "
    'changed anything. Say "undo" to take back your last change.'
)
STALE_DATA = "act:undo"  # sent before an Undo button said which changes it was for


def undone_text(result: undo_cases.Undone, voice: VoiceSettings) -> str:
    """What an Undo says it took back, naming it."""
    if isinstance(result, undo_cases.TripUndo | undo_cases.SpaceUndo):
        return result.message()
    tx = result.transaction
    what = f"{tx.amount} {tx.counterparty}" if tx.counterparty else str(tx.amount)
    return phrase(Phrase.UNDONE, voice, kind=result.undone.value, what=what)


async def shared_data(
    uow: UnitOfWork, actor: UserId, made: list[int], batch: UUID | None
) -> str | None:
    """The data of the Undo under a reply that made the ledger revisions ``made`` and the
    itinerary changes of ``batch``; None when none of it can be undone, or it is too much to
    name in a button."""
    scope = await undo_cases.open_scope(uow, actor, made, batch)
    return scope.data() if scope else None


async def scoped(
    uow: UnitOfWork, actor: UserId, data: str, now: datetime, voice: VoiceSettings
) -> str:
    """What a tap on a reply's Undo says: what it took back, or why it changed nothing (undone
    already, changed again since, or a button too old to say what it was for)."""
    scope = undo_scope.Scope.parse(data)
    if scope is None:
        return STALE if data == STALE_DATA else UNKNOWN
    try:
        results = await undo_cases.undo_scope(uow, actor, scope, now=now)
    except NexusError as exc:
        return undo_cases.said(exc)
    return "\n".join(undone_text(r, voice) for r in results)
