"""Splitting costs, what others paid, and settling up."""

import logging
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from nexus.application import trip_split as split_cases
from nexus.application import trips as trip_cases
from nexus.channels.web.security import Auth, Runtime, WebRuntime
from nexus.channels.web.shapes import MoneyOut, money
from nexus.channels.web.travel.shapes import (
    PREFIX,
    Model,
    PaidByOtherOut,
    TripOut,
    _open,
    _paid,
    _today,
    _trip,
    _uuid,
)
from nexus.domain.errors import InvalidInput
from nexus.domain.money import Money
from nexus.domain.trips import (
    MAX_COMPANIONS,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix=PREFIX)


# --- splitting costs, what others paid, and settling up -----------------------------------


class SplitEvenlyIn(Model):
    on: bool


@router.put("/trips/{trip_id}/split-evenly")
async def split_evenly(trip_id: str, body: SplitEvenlyIn, auth: Auth, web: Runtime) -> TripOut:
    """Whether the trip offers to split its costs evenly with the people going. Changes
    nothing in the ledger."""
    await _open(web, auth, trip_id, owner_only=True)
    trip = await split_cases.set_split_evenly(web.uow(), auth.user, _uuid(trip_id), body.on)
    return _trip(trip, _today(auth, web), owner_name=auth.user.display_name)


class SplitIn(Model):
    # Exactly one of the two: these expenses, or every cost not split yet.
    transaction_ids: list[UUID] | None = Field(
        None, min_length=1, max_length=trip_cases.MAX_EXPENSES
    )
    all: bool = False


class SplitDoneOut(Model):
    transaction_id: UUID
    counterparty: str | None
    amount: MoneyOut
    own_share: MoneyOut  # the user's equal part of the bill


class SplitSkippedOut(Model):
    transaction_id: UUID
    reason: str


class SplitOut(Model):
    with_people: list[str]  # everyone else on the trip, who the costs were split with
    done: list[SplitDoneOut]
    skipped: list[SplitSkippedOut]  # split meanwhile, not on the trip, or can't be split


@router.post("/trips/{trip_id}/split")
async def split_costs(trip_id: str, body: SplitIn, auth: Auth, web: Runtime) -> SplitOut:
    """Splits the trip's costs evenly with everyone else on it (each person's IOU, the
    user's share included), as ``split_bill`` does. 422 without other travellers, or
    unless exactly one of ``transaction_ids`` and ``all: true`` is given. Expenses split
    meanwhile are skipped and listed, never changed."""
    await _open(web, auth, trip_id, owner_only=True)
    if (body.transaction_ids is None) == (not body.all):
        raise InvalidInput("give transaction_ids, or all: true, but not both")
    outcome = await split_cases.split_trip_costs(
        web.uow,
        web.rates,
        auth.user,
        _uuid(trip_id),
        None if body.all else body.transaction_ids,
        now=web.clock(),
    )
    return SplitOut(
        with_people=outcome.with_people,
        done=[
            SplitDoneOut(
                transaction_id=d.transaction_id,
                counterparty=d.counterparty,
                amount=money(d.amount),
                own_share=money(d.own_share),
            )
            for d in outcome.done
        ],
        skipped=[
            SplitSkippedOut(transaction_id=k.transaction_id, reason=k.reason)
            for k in outcome.skipped
        ],
    )


class KeepMineIn(Model):
    transaction_ids: list[UUID] = Field(min_length=1, max_length=trip_cases.MAX_EXPENSES)
    keep: bool = True  # false offers them for splitting again


class KeepMineOut(Model):
    just_mine: list[UUID]


@router.post("/trips/{trip_id}/keep-mine")
async def keep_mine(trip_id: str, body: KeepMineIn, auth: Auth, web: Runtime) -> KeepMineOut:
    """Marks expenses on the trip "just mine", so they aren't offered for splitting
    again (``keep: false`` offers them again). 404 for one that isn't an expense on
    this trip."""
    await _open(web, auth, trip_id, owner_only=True)
    trip = await split_cases.keep_mine(
        web.uow(), auth.user, _uuid(trip_id), body.transaction_ids, keep=body.keep
    )
    return KeepMineOut(just_mine=list(trip.not_split))


class PaidByOtherIn(Model):
    person: str = Field(min_length=1, max_length=100)  # a traveller on the trip
    amount: str = Field(max_length=32)  # the whole bill
    currency: str | None = Field(None, pattern="^[A-Za-z]{3}$")  # default: the home currency
    note: str | None = Field(None, max_length=100)  # what it was for
    paid_on: date | None = None  # default: today
    # The other travellers sharing it, besides the payer and the user; left out: everyone.
    split_with: list[str] | None = Field(None, max_length=MAX_COMPANIONS)


def _payment_args(auth: Auth, web: WebRuntime, body: PaidByOtherIn) -> dict[str, Any]:
    return {
        "person": body.person,
        "amount": Money.of(
            body.amount.replace(",", ""), (body.currency or auth.user.home_currency).upper()
        ),
        "note": body.note,
        "paid_on": body.paid_on or _today(auth, web),
        "split_with": body.split_with,
    }


@router.post("/trips/{trip_id}/paid-by-others", status_code=201)
async def add_paid_by_other(
    trip_id: str, body: PaidByOtherIn, auth: Auth, web: Runtime
) -> PaidByOtherOut:
    """Notes that a fellow traveller paid for something and the user shares it; the
    user's equal share is what they owe that person. Nothing goes in the ledger until
    they settle up. 422 for someone who isn't on the trip."""
    await _open(web, auth, trip_id, owner_only=True)
    payment = await split_cases.add_paid_by_other(
        web.uow(), auth.user, _uuid(trip_id), now=web.clock(), **_payment_args(auth, web, body)
    )
    return _paid(payment)


@router.put("/trips/{trip_id}/paid-by-others/{payment_id}")
async def edit_paid_by_other(
    trip_id: str, payment_id: str, body: PaidByOtherIn, auth: Auth, web: Runtime
) -> PaidByOtherOut:
    """Changes a payment that isn't settled yet (409 once it is)."""
    await _open(web, auth, trip_id, owner_only=True)
    payment = await split_cases.edit_paid_by_other(
        web.uow(),
        auth.user,
        _uuid(trip_id),
        _uuid(payment_id, "payment"),
        **_payment_args(auth, web, body),
    )
    return _paid(payment)


@router.delete("/trips/{trip_id}/paid-by-others/{payment_id}", status_code=204)
async def delete_paid_by_other(trip_id: str, payment_id: str, auth: Auth, web: Runtime) -> None:
    await _open(web, auth, trip_id, owner_only=True)
    await split_cases.delete_paid_by_other(
        web.uow(), auth.user, _uuid(trip_id), _uuid(payment_id, "payment")
    )


class SettleIn(Model):
    person: str = Field(min_length=1, max_length=100)
    # Also record the user's share of what the person paid as an expense. What they owe
    # the user is always recorded as money in when it is marked paid back.
    log: bool = True


class SettleOut(Model):
    person: str
    ious_repaid: int
    payments_settled: int
    income: list[MoneyOut]  # money in recorded for the shares they paid back
    expenses: list[MoneyOut]  # money out recorded for the user's share of what they paid


@router.post("/trips/{trip_id}/settle")
async def settle_person(trip_id: str, body: SettleIn, auth: Auth, web: Runtime) -> SettleOut:
    """Records that the user and one person are square for this trip: their open IOUs on
    the trip are marked paid back (recording the money in) and what they paid for the
    trip is settled, with ``log`` the user's share of it recorded as an expense. Moves
    no money. 422 when nothing is open with that person; safe to repeat."""
    await _open(web, auth, trip_id, owner_only=True)
    done = await split_cases.settle_person(
        web.uow,
        web.rates,
        auth.user,
        _uuid(trip_id),
        body.person,
        log=body.log,
        now=web.clock(),
    )
    return SettleOut(
        person=done.person,
        ious_repaid=done.ious_repaid,
        payments_settled=done.payments_settled,
        income=[money(t.amount) for t in done.income],
        expenses=[money(t.amount) for t in done.expenses],
    )
