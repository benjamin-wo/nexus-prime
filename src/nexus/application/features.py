"""Per-user feature switches (ADR 0007, rule 2): one check, ``feature_on``.

The global flag is the kill switch: when it is off the feature is off for everyone, whatever
``user_features`` says. When it is on, the user's own row decides, and a user with no row has
the feature off. So nothing changes for any user until a row is written for them.
"""

import logging
from datetime import datetime
from typing import cast

from nexus.application.feature_ports import FeatureUnitOfWork
from nexus.application.ports import UnitOfWork
from nexus.domain.ledger import UserId

log = logging.getLogger(__name__)

STAGE = "stage"
SPACES = "spaces"  # ADR 0009: off for everyone until a row says otherwise
SEED = "seed"


def _with_features(uow: UnitOfWork) -> FeatureUnitOfWork:
    # ``UnitOfWork`` is at its size limit (see feature_ports.py), so ``features`` lives on the
    # SQL unit of work and is named here, not on the protocol.
    return cast(FeatureUnitOfWork, uow)


async def feature_on(
    uow: UnitOfWork, global_on: bool, user_id: UserId, feature: str = STAGE
) -> bool:
    """Whether ``feature`` is on for the user. ``global_on`` is the feature's global flag
    (for the Stage, ``settings.stage_demo_enabled``): False means False for everyone, without
    reading the table."""
    if not global_on:
        return False
    work = _with_features(uow)
    async with work:
        return bool(await work.features.get(user_id, feature))


async def set_feature(
    uow: UnitOfWork,
    user_id: UserId,
    feature: str,
    enabled: bool,
    *,
    set_by: str,
    now: datetime,
) -> None:
    """Turn ``feature`` on or off for the user, whatever it was."""
    work = _with_features(uow)
    async with work:
        await work.features.set(user_id, feature, enabled=enabled, set_by=set_by, at=now)
        await work.commit()


async def seed_owner_feature(
    uow: UnitOfWork,
    owner_telegram_id: int | None,
    feature: str,
    *,
    now: datetime,
) -> bool:
    """Switch ``feature`` on for the owner (the user whose Telegram id is the configured owner
    id) unless they already have a row for it: a row the owner later turned off stays off.
    False, and one log line, when no owner is configured or has signed up yet."""
    if owner_telegram_id is None:
        log.info("feature %s: no owner id is configured; nothing seeded", feature)
        return False
    work = _with_features(uow)
    async with work:
        owner = await work.ledger.get_user_by_telegram_id(owner_telegram_id)
        if owner is None:
            log.info("feature %s: the owner has not signed up yet; nothing seeded", feature)
            return False
        written = await work.features.seed(owner.id, feature, enabled=True, set_by=SEED, at=now)
        await work.commit()
        return written
