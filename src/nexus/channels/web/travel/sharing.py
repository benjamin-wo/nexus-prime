"""The share link, and the people on the trip: invites, members and activity."""

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Response

from nexus.application import trip_access as access_cases
from nexus.application import trips as trip_cases
from nexus.channels.web.security import Auth, Runtime, TripAuth, limit
from nexus.channels.web.travel.shapes import PREFIX, Model, _open, _uuid
from nexus.domain.demo import forbid
from nexus.domain.ledger import UserId

router = APIRouter(prefix=PREFIX)


# --- the read-only link for the people going ---------------------------------------------


class ShareOut(Model):
    token: str | None  # the link is /shared/<token>; None when the trip isn't shared
    # Whether the link shows flights, stays and tickets (on unless turned off). Money,
    # booking references, notes and who's going are never shown.
    show_bookings: bool = True


class ShareIn(Model):
    renew: bool = False  # a new link; the old one stops working
    # Show flights, stays and tickets on the link. Left out, the link keeps its setting
    # (on for a new one).
    show_bookings: bool | None = None


@router.get("/trips/{trip_id}/share")
async def get_share(trip_id: str, auth: Auth, web: Runtime) -> ShareOut:
    await _open(web, auth, trip_id, owner_only=True)
    share = await trip_cases.share_link(web.uow(), auth.user.id, _uuid(trip_id))
    return (
        ShareOut(token=share.token, show_bookings=share.show_bookings)
        if share
        else ShareOut(token=None)
    )


@router.post("/trips/{trip_id}/share")
async def share_trip(trip_id: str, body: ShareIn, auth: Auth, web: Runtime) -> ShareOut:
    """The trip's read-only link, made if it has none (or anew with ``renew``). With
    ``show_bookings`` it also sets whether the link shows flights, stays and tickets."""
    forbid(auth.user, "A shared trip link")
    await _open(web, auth, trip_id, owner_only=True)
    share = await trip_cases.share_trip(
        web.uow(),
        auth.user.id,
        _uuid(trip_id),
        renew=body.renew,
        show_bookings=body.show_bookings,
        now=web.clock(),
    )
    return ShareOut(token=share.token, show_bookings=share.show_bookings)


@router.delete("/trips/{trip_id}/share", status_code=204)
async def stop_sharing(trip_id: str, auth: Auth, web: Runtime) -> Response:
    await _open(web, auth, trip_id, owner_only=True)
    await trip_cases.stop_sharing(web.uow(), auth.user.id, _uuid(trip_id))
    return Response(status_code=204)


# --- people on the trip: invites, members and what they changed -----------------------------


class TripInviteOut(Model):
    id: UUID
    created_at: datetime
    expires_at: datetime


class IssuedInviteOut(TripInviteOut):
    token: str  # shown this once; only its hash is kept
    url: str  # where the person opens it: /trip-invite/<token>


@router.post("/trips/{trip_id}/invites", status_code=201)
async def create_invite(trip_id: str, auth: Auth, web: Runtime) -> IssuedInviteOut:
    """A single-use link that adds one person to the trip, valid for 7 days. Owner only.
    Anyone who opens it and signs in with Telegram can edit the trip's plan (never its
    money). Someone with no account gets a guest one, but only if the app's owner made
    the link."""
    await _open(web, auth, trip_id, owner_only=True)
    limit(web, auth, "invite")
    issued = await access_cases.create_invite(web.uow(), auth.user, _uuid(trip_id), now=web.clock())
    invite = issued.invite
    return IssuedInviteOut(
        id=invite.id,
        created_at=invite.created_at,
        expires_at=invite.expires_at,
        token=issued.token,
        url=f"{web.origin}/trip-invite/{issued.token}",
    )


@router.get("/trips/{trip_id}/invites")
async def list_invites(trip_id: str, auth: Auth, web: Runtime) -> list[TripInviteOut]:
    """The trip's links that can still be used (never the links themselves). Owner only."""
    await _open(web, auth, trip_id, owner_only=True)
    found = await access_cases.open_invites(web.uow(), auth.user, _uuid(trip_id), now=web.clock())
    return [TripInviteOut(id=i.id, created_at=i.created_at, expires_at=i.expires_at) for i in found]


@router.delete("/trips/{trip_id}/invites/{invite_id}", status_code=204)
async def revoke_invite(trip_id: str, invite_id: str, auth: Auth, web: Runtime) -> None:
    """Cancels a link that hasn't been used. Owner only."""
    await _open(web, auth, trip_id, owner_only=True)
    await access_cases.revoke_invite(
        web.uow(), auth.user, _uuid(trip_id), _uuid(invite_id, "invite"), now=web.clock()
    )


class MemberOut(Model):
    id: UUID
    name: str  # as they sign in with Telegram; "Someone" if they never gave one
    role: str  # owner or member
    added_at: datetime | None  # null for the owner
    you: bool


@router.get("/trips/{trip_id}/members")
async def list_members(trip_id: str, auth: TripAuth, web: Runtime) -> list[MemberOut]:
    """The owner and everyone added to the trip. Anyone on the trip may ask."""
    await _open(web, auth, trip_id)
    found = await access_cases.list_members(web.uow(), auth.user, _uuid(trip_id))
    return [
        MemberOut(
            id=m.user_id,
            name=m.name,
            role=m.role.value,
            added_at=m.added_at,
            you=m.user_id == auth.user.id,
        )
        for m in found
    ]


@router.delete("/trips/{trip_id}/members/{member_id}", status_code=204)
async def remove_member(trip_id: str, member_id: str, auth: TripAuth, web: Runtime) -> None:
    """The owner takes someone off the trip; a member can only remove themselves (leave).
    Their access ends at once."""
    await _open(web, auth, trip_id)
    await access_cases.remove_member(
        web.uow(), auth.user, _uuid(trip_id), UserId(_uuid(member_id, "member"))
    )


class ActivityOut(Model):
    actor: str
    summary: str  # "added Dinner at Sushi Ten"
    at: datetime


@router.get("/trips/{trip_id}/activity")
async def trip_activity(trip_id: str, auth: TripAuth, web: Runtime) -> list[ActivityOut]:
    """The latest 20 changes to the plan by the people on a shared trip, newest first."""
    await _open(web, auth, trip_id)
    found = await access_cases.activity(web.uow(), auth.user, _uuid(trip_id))
    return [ActivityOut(actor=a.actor, summary=a.summary, at=a.at) for a in found]


class JoinedOut(Model):
    trip_id: UUID
    new: bool  # false when they were on the trip already
    own: bool = False  # true when the link is their own trip's: nothing is joined


@router.post("/invites/{token}/accept")
async def accept_invite(token: str, auth: TripAuth, web: Runtime) -> JoinedOut:
    """Joins the trip an invite link is for, for anyone signed in (guests included).
    The link works once. 404 for one that is unknown, used, cancelled or expired. The
    owner opening their own trip's link gets the trip back with ``own`` true and joins
    nothing, so the page can open it."""
    limit(web, auth, "join")
    joined = await access_cases.accept_invite(web.uow(), auth.user, token, now=web.clock())
    return JoinedOut(trip_id=joined.trip_id, new=joined.new, own=joined.own)
