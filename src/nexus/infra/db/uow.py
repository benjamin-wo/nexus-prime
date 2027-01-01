from types import TracebackType
from typing import Self

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

from nexus.application.acting import current_user_id
from nexus.domain.ledger import UserId
from nexus.infra.db.card_spend_repository import SqlCardSpendRepository
from nexus.infra.db.email_repository import SqlEmailRepository
from nexus.infra.db.external_cache_repository import SqlExternalCacheRepository
from nexus.infra.db.feature_repository import SqlFeatureRepository
from nexus.infra.db.food_repository import SqlFoodRepository
from nexus.infra.db.gym_repository import SqlGymRepository
from nexus.infra.db.health_repository import SqlHealthRepository
from nexus.infra.db.investment_repository import SqlInvestmentRepository
from nexus.infra.db.ledger_repository import SqlLedgerRepository
from nexus.infra.db.memory_repository import SqlMemoryRepository
from nexus.infra.db.notification_repository import SqlNotificationRepository
from nexus.infra.db.planning_repository import SqlJobQueue, SqlPlanningRepository
from nexus.infra.db.rate_repository import SqlRateRepository
from nexus.infra.db.runs_repository import SqlRunRepository
from nexus.infra.db.space_change_repository import SqlSpaceChangeRepository
from nexus.infra.db.space_repository import SqlSpaceRepository
from nexus.infra.db.space_suggestion_repository import SqlSpaceSuggestionRepository
from nexus.infra.db.statement_repository import SqlStatementRepository
from nexus.infra.db.trip_repository import SqlTripRepository
from nexus.infra.db.undo_repository import SqlUndoLog
from nexus.infra.db.user_data import SqlUserData
from nexus.infra.db.web_repository import SqlWebRepository


class SqlUnitOfWork:
    """One connection and one transaction. Rolls back unless committed."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._connection: AsyncConnection | None = None
        self._transaction: AsyncTransaction | None = None
        self._used = False
        self._user_id: UserId | None = None
        self._ledger: SqlLedgerRepository | None = None
        self._planning: SqlPlanningRepository | None = None
        self._jobs: SqlJobQueue | None = None
        self._email: SqlEmailRepository | None = None
        self._notifications: SqlNotificationRepository | None = None
        self._memory: SqlMemoryRepository | None = None
        self._statements: SqlStatementRepository | None = None
        self._runs: SqlRunRepository | None = None
        self._gym: SqlGymRepository | None = None
        self._health: SqlHealthRepository | None = None
        self._food: SqlFoodRepository | None = None
        self._investments: SqlInvestmentRepository | None = None
        self._trips: SqlTripRepository | None = None
        self._rates: SqlRateRepository | None = None
        self._web: SqlWebRepository | None = None
        self._external_cache: SqlExternalCacheRepository | None = None
        self._user_data: SqlUserData | None = None
        self._features: SqlFeatureRepository | None = None
        self._undo_log: SqlUndoLog | None = None
        self._card_spend: SqlCardSpendRepository | None = None
        self._spaces: SqlSpaceRepository | None = None
        self._space_changes: SqlSpaceChangeRepository | None = None
        self._space_suggestions: SqlSpaceSuggestionRepository | None = None

    @property
    def ledger(self) -> SqlLedgerRepository:
        if self._ledger is None:
            raise RuntimeError("unit of work is not active")
        return self._ledger

    @property
    def planning(self) -> SqlPlanningRepository:
        if self._planning is None:
            raise RuntimeError("unit of work is not active")
        return self._planning

    @property
    def jobs(self) -> SqlJobQueue:
        if self._jobs is None:
            raise RuntimeError("unit of work is not active")
        return self._jobs

    @property
    def email(self) -> SqlEmailRepository:
        if self._email is None:
            raise RuntimeError("unit of work is not active")
        return self._email

    @property
    def notifications(self) -> SqlNotificationRepository:
        if self._notifications is None:
            raise RuntimeError("unit of work is not active")
        return self._notifications

    @property
    def memory(self) -> SqlMemoryRepository:
        if self._memory is None:
            raise RuntimeError("unit of work is not active")
        return self._memory

    @property
    def statements(self) -> SqlStatementRepository:
        if self._statements is None:
            raise RuntimeError("unit of work is not active")
        return self._statements

    @property
    def runs(self) -> SqlRunRepository:
        if self._runs is None:
            raise RuntimeError("unit of work is not active")
        return self._runs

    @property
    def gym(self) -> SqlGymRepository:
        if self._gym is None:
            raise RuntimeError("unit of work is not active")
        return self._gym

    @property
    def health(self) -> SqlHealthRepository:
        if self._health is None:
            raise RuntimeError("unit of work is not active")
        return self._health

    @property
    def food(self) -> SqlFoodRepository:
        if self._food is None:
            raise RuntimeError("unit of work is not active")
        return self._food

    @property
    def investments(self) -> SqlInvestmentRepository:
        if self._investments is None:
            raise RuntimeError("unit of work is not active")
        return self._investments

    @property
    def trips(self) -> SqlTripRepository:
        if self._trips is None:
            raise RuntimeError("unit of work is not active")
        return self._trips

    @property
    def rates(self) -> SqlRateRepository:
        if self._rates is None:
            raise RuntimeError("unit of work is not active")
        return self._rates

    @property
    def web(self) -> SqlWebRepository:
        if self._web is None:
            raise RuntimeError("unit of work is not active")
        return self._web

    @property
    def external_cache(self) -> SqlExternalCacheRepository:
        if self._external_cache is None:
            raise RuntimeError("unit of work is not active")
        return self._external_cache

    @property
    def user_data(self) -> SqlUserData:
        if self._user_data is None:
            raise RuntimeError("unit of work is not active")
        return self._user_data

    @property
    def features(self) -> SqlFeatureRepository:
        if self._features is None:
            raise RuntimeError("unit of work is not active")
        return self._features

    @property
    def undo_log(self) -> SqlUndoLog:
        if self._undo_log is None:
            raise RuntimeError("unit of work is not active")
        return self._undo_log

    @property
    def card_spend(self) -> SqlCardSpendRepository:
        if self._card_spend is None:
            raise RuntimeError("unit of work is not active")
        return self._card_spend

    @property
    def spaces(self) -> SqlSpaceRepository:
        if self._spaces is None:
            raise RuntimeError("unit of work is not active")
        return self._spaces

    @property
    def space_changes(self) -> SqlSpaceChangeRepository:
        if self._space_changes is None:
            raise RuntimeError("unit of work is not active")
        return self._space_changes

    @property
    def space_suggestions(self) -> SqlSpaceSuggestionRepository:
        if self._space_suggestions is None:
            raise RuntimeError("unit of work is not active")
        return self._space_suggestions

    async def __aenter__(self) -> Self:
        if self._used:
            raise RuntimeError("a unit of work can only be used once")
        self._used = True
        self._connection = await self._engine.connect()
        self._user_id = current_user_id()
        try:
            await self._begin()
        except BaseException:
            await self._connection.close()
            raise
        self._ledger = SqlLedgerRepository(self._connection)
        self._planning = SqlPlanningRepository(self._connection)
        self._jobs = SqlJobQueue(self._connection)
        self._email = SqlEmailRepository(self._connection)
        self._notifications = SqlNotificationRepository(self._connection)
        self._memory = SqlMemoryRepository(self._connection)
        self._statements = SqlStatementRepository(self._connection)
        self._runs = SqlRunRepository(self._connection)
        self._gym = SqlGymRepository(self._connection)
        self._health = SqlHealthRepository(self._connection)
        self._food = SqlFoodRepository(self._connection)
        self._investments = SqlInvestmentRepository(self._connection)
        self._trips = SqlTripRepository(self._connection)
        self._rates = SqlRateRepository(self._connection)
        self._web = SqlWebRepository(self._connection)
        self._external_cache = SqlExternalCacheRepository(self._connection)
        self._user_data = SqlUserData(self._connection)
        self._features = SqlFeatureRepository(self._connection)
        self._undo_log = SqlUndoLog(self._connection)
        self._card_spend = SqlCardSpendRepository(self._connection)
        self._spaces = SqlSpaceRepository(self._connection)
        self._space_changes = SqlSpaceChangeRepository(self._connection)
        self._space_suggestions = SqlSpaceSuggestionRepository(self._connection)
        return self

    async def _begin(self) -> None:
        if self._connection is None:
            raise RuntimeError("unit of work is not active")
        self._transaction = await self._connection.begin()
        if self._user_id is not None:
            # Row-level security: this transaction sees and writes only this user's rows
            # (and a trip's, if they are on it). Transaction-local, so it never outlives it.
            await self._connection.execute(
                text("SELECT set_config('app.user_id', :id, true)"), {"id": str(self._user_id)}
            )

    async def commit(self) -> None:
        if self._transaction is None:
            raise RuntimeError("unit of work is not active")
        await self._transaction.commit()
        # Work after a commit runs in a new transaction: name the user again, so it never
        # falls back to seeing everyone's rows.
        await self._begin()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if self._transaction is not None and self._transaction.is_active:
                await self._transaction.rollback()
        finally:
            if self._connection is not None:
                await self._connection.close()
