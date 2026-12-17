"""``feature_on``: the global flag is the kill switch, then the user's own row decides, and no
row means off. On a fake unit of work; the real table is in tests/integration/test_features.py."""

from datetime import UTC, datetime
from types import TracebackType
from typing import Any, cast
from uuid import uuid4

from nexus.application.features import (
    SEED,
    STAGE,
    feature_on,
    seed_owner_feature,
    set_feature,
)
from nexus.domain.ledger import UserId

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
ANN = UserId(uuid4())
BEN = UserId(uuid4())


class Features:
    def __init__(self) -> None:
        self.rows: dict[tuple[UserId, str], tuple[bool, str]] = {}
        self.reads = 0

    async def get(self, user_id: UserId, feature: str) -> bool | None:
        self.reads += 1
        row = self.rows.get((user_id, feature))
        return row[0] if row else None

    async def set(
        self, user_id: UserId, feature: str, *, enabled: bool, set_by: str, at: datetime
    ) -> None:
        self.rows[(user_id, feature)] = (enabled, set_by)

    async def seed(
        self, user_id: UserId, feature: str, *, enabled: bool, set_by: str, at: datetime
    ) -> bool:
        if (user_id, feature) in self.rows:
            return False
        self.rows[(user_id, feature)] = (enabled, set_by)
        return True


class Ledger:
    def __init__(self, owner: UserId | None) -> None:
        self._owner = owner

    async def get_user_by_telegram_id(self, telegram_user_id: int) -> Any:
        if self._owner is None or telegram_user_id != 7:
            return None
        return type("U", (), {"id": self._owner})()


class Uow:
    def __init__(self, features: Features, owner: UserId | None = None) -> None:
        self.features = features
        self.ledger = Ledger(owner)
        self.commits = 0

    async def __aenter__(self) -> "Uow":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1


def on(features: Features, *, flag: bool, user: UserId = ANN) -> Any:
    return feature_on(cast(Any, Uow(features)), flag, user, STAGE)


async def test_the_global_flag_off_is_off_for_everyone_whatever_the_rows() -> None:
    features = Features()
    features.rows[(ANN, STAGE)] = (True, "owner")
    assert await on(features, flag=False) is False
    assert features.reads == 0  # not even read


async def test_no_row_is_off() -> None:
    assert await on(Features(), flag=True) is False


async def test_a_row_turned_on_is_on_for_that_user_only() -> None:
    features = Features()
    features.rows[(ANN, STAGE)] = (True, "owner")
    assert await on(features, flag=True) is True
    assert await on(features, flag=True, user=BEN) is False


async def test_a_row_turned_off_is_off() -> None:
    features = Features()
    features.rows[(ANN, STAGE)] = (False, "ann")
    assert await on(features, flag=True) is False


async def test_a_feature_is_its_own_switch() -> None:
    features = Features()
    features.rows[(ANN, "other")] = (True, "owner")
    assert await on(features, flag=True) is False


async def test_set_feature_writes_and_commits() -> None:
    features = Features()
    uow = Uow(features)
    await set_feature(cast(Any, uow), ANN, STAGE, True, set_by="owner", now=NOW)
    assert features.rows[(ANN, STAGE)] == (True, "owner")
    assert uow.commits == 1


async def test_the_owner_is_seeded_on_once_and_a_changed_row_stays() -> None:
    features = Features()

    def uow() -> Any:
        return Uow(features, owner=ANN)

    assert await seed_owner_feature(uow(), 7, STAGE, now=NOW) is True
    assert features.rows[(ANN, STAGE)] == (True, SEED)
    features.rows[(ANN, STAGE)] = (False, "ann")  # the owner turned it off
    assert await seed_owner_feature(uow(), 7, STAGE, now=NOW) is False
    assert features.rows[(ANN, STAGE)] == (False, "ann")


async def test_no_owner_user_seeds_nothing() -> None:
    features = Features()
    assert await seed_owner_feature(cast(Any, Uow(features)), 7, STAGE, now=NOW) is False
    assert (
        await seed_owner_feature(cast(Any, Uow(features, owner=ANN)), None, STAGE, now=NOW) is False
    )
    assert features.rows == {}
