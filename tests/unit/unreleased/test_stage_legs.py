from nexus.application.routes import Leg, RoutesError
from nexus.domain.ledger import UserId
from nexus.domain.routes import Mode
from nexus.unreleased.stage.legs import routes_leg_time
from nexus.unreleased.stage.schemas import ItinerarySlot

from .stage_fakes import USER

PID_A = "ChIJ8cM8zdaoAWARPR27azYdlsA"
PID_B = "ChIJN1t_tDeuEmsRUsoyG83frY4"


def slot(place_id: str | None) -> ItinerarySlot:
    return ItinerarySlot(
        slot_id="s", anchor_ref="#1", start="09:00", duration_min=30, title="X", kind="sight",
        place_id=place_id,
    )  # fmt: skip


class FakeRoutes:
    def __init__(self, leg: Leg | None = None, fail: bool = False) -> None:
        self.leg_to_give = leg
        self.fail = fail
        self.calls: list[tuple[UserId, str, str, Mode]] = []

    async def leg(self, user_id: UserId, origin: str, destination: str, mode: Mode) -> Leg | None:
        self.calls.append((user_id, origin, destination, mode))
        if self.fail:
            raise RoutesError("down")
        return self.leg_to_give


async def test_a_leg_is_asked_by_place_id_and_rounded_to_minutes() -> None:
    routes = FakeRoutes(Leg(seconds=38 * 60 + 20, metres=9000))
    minutes = await routes_leg_time(routes, USER)(slot(PID_A), slot(PID_B), "transit")
    assert minutes == 38
    assert routes.calls == [(USER, PID_A, PID_B, Mode.TRANSIT)]


async def test_modes_map_to_the_routes_modes() -> None:
    routes = FakeRoutes(Leg(seconds=600, metres=700))
    leg_time = routes_leg_time(routes, USER)
    for mode, expected in (("walk", Mode.WALK), ("transit", Mode.TRANSIT), ("drive", Mode.DRIVE)):
        await leg_time(slot(PID_A), slot(PID_B), mode)  # type: ignore[arg-type]
        assert routes.calls[-1][3] is expected


async def test_stops_without_place_ids_are_not_asked() -> None:
    routes = FakeRoutes(Leg(seconds=600, metres=700))
    leg_time = routes_leg_time(routes, USER)
    assert await leg_time(slot(None), slot(PID_B), "walk") is None
    assert await leg_time(slot(PID_A), slot("not a place id!"), "walk") is None
    assert routes.calls == []


async def test_no_route_a_zero_answer_and_failures_are_none_and_never_raise() -> None:
    assert await routes_leg_time(FakeRoutes(None), USER)(slot(PID_A), slot(PID_B), "walk") is None
    zero = FakeRoutes(Leg(seconds=0, metres=0))
    assert await routes_leg_time(zero, USER)(slot(PID_A), slot(PID_B), "walk") is None
    broken = FakeRoutes(fail=True)
    assert await routes_leg_time(broken, USER)(slot(PID_A), slot(PID_B), "walk") is None


async def test_a_short_answer_is_at_least_a_minute() -> None:
    routes = FakeRoutes(Leg(seconds=10, metres=10))
    assert await routes_leg_time(routes, USER)(slot(PID_A), slot(PID_B), "walk") == 1
