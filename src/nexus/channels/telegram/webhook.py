"""POST /telegram/webhook.

Accepts an update only with Telegram's secret token, records its update_id so a
redelivery is ignored, answers 200 at once and handles it in the background.
Only allow-listed users in private chats are served.
"""

import asyncio
import contextlib
import hmac
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from nexus.agent.forwarded import marked
from nexus.agent.service import AgentService, Button, Picture, Reply, is_undo
from nexus.agent.tools import UowFactory
from nexus.agent.view_links import open_in_nexus
from nexus.application import acting, ops
from nexus.application import speech as speech_rules
from nexus.application.access import NO_WEB_ACCESS, create_invite, has_web_access, issue_login_link
from nexus.application.clock import utcnow
from nexus.application.device_signin import DeviceSignin, display_code
from nexus.application.inbound import claim_event
from nexus.application.limits import RateLimited, RateLimiter
from nexus.application.undo_scope import PREFIX as UNDO_PREFIX
from nexus.application.users import RegisterUser, register_user
from nexus.channels.telegram.client import LINK, MAX_DOWNLOAD, TelegramClient, TelegramError
from nexus.domain.errors import Forbidden
from nexus.domain.ledger import Role, UserId
from nexus.settings import Settings

log = logging.getLogger(__name__)
router = APIRouter()

PRIVATE = "This is a private assistant."
FAILED = "Sorry, something went wrong on my side. Please try again."
# After a button that could not be handled: said at once, and the buttons are put back.
FAILED_TAP = "Sorry, that button didn't work. Tap it again to retry, or tell me what you wanted."

# The Undo button comes off a reply after this long (typing "undo" still works),
# so old messages don't keep offering to undo whatever happens to be latest.
UNDO_FOR = timedelta(minutes=5)
UNDO_EXPIRE = "telegram.undo_expire"
# Images Telegram sends as files that the models can read; PDFs are read for their text.
IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
PDF = "application/pdf"
UNREADABLE_FILE = (
    "I can read photos, JPEG, PNG and WebP images, and PDFs. Send it as a photo instead."
)
# Where Telegram says a message was forwarded from (the field names changed over time).
FORWARD_FIELDS = ("forward_origin", "forward_from", "forward_from_chat", "forward_sender_name",
                  "forward_date")  # fmt: skip
# Photos sent together arrive as separate updates; wait this long for the rest.
ALBUM_WAIT = 1.5
_albums: dict[str, list[dict[str, Any]]] = {}
# Telegram shows "typing…" for about 5 seconds; it's sent again this often until
# the reply goes out.
TYPING_EVERY = 4.0
ONE_SHOT = (
    "hitl:", "bill:", "salary:", "rule:", "email:", "run:", "hold:", "plan:", "trip:", "card:",
    "space:",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class TelegramRuntime:
    settings: Settings
    uow: UowFactory
    service: AgentService
    client: TelegramClient
    clock: Callable[[], datetime] = field(default=utcnow)
    limits: RateLimiter = field(default_factory=RateLimiter)  # per user: the /web command
    devices: DeviceSignin = field(default_factory=lambda: DeviceSignin(utcnow))


def _runtime(request: Request) -> TelegramRuntime:
    runtime: TelegramRuntime | None = getattr(request.app.state, "telegram", None)
    if runtime is None:
        raise HTTPException(status_code=404)
    return runtime


@router.post("/telegram/webhook")
async def webhook(request: Request, background: BackgroundTasks) -> dict[str, bool]:
    runtime = _runtime(request)
    secret = runtime.settings.telegram_webhook_secret
    given = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if secret is None or not hmac.compare_digest(
        given.encode(), secret.get_secret_value().encode()
    ):
        raise HTTPException(status_code=401)
    try:
        update = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400) from exc
    update_id = update.get("update_id") if isinstance(update, dict) else None
    if not isinstance(update_id, int):
        raise HTTPException(status_code=400)
    if not await claim_event(runtime.uow(), "telegram", str(update_id)):
        return {"ok": True}
    background.add_task(handle_update, runtime, update)
    return {"ok": True}


async def _actor(runtime: TelegramRuntime, sender: dict[str, Any], chat_id: int) -> UserId | None:
    telegram_id = sender.get("id")
    if (
        not isinstance(telegram_id, int)
        or telegram_id not in runtime.settings.allowed_telegram_user_ids
    ):
        return None
    is_owner = telegram_id == runtime.settings.admin_telegram_chat_id
    registration = await register_user(
        runtime.uow(),
        RegisterUser(
            telegram_user_id=telegram_id,
            telegram_chat_id=chat_id,
            home_currency=runtime.settings.default_home_currency,
            timezone=runtime.settings.default_timezone,
            role=Role.OWNER if is_owner else Role.MEMBER,
        ),
    )
    return registration.user.id


@contextlib.asynccontextmanager
async def typing(runtime: TelegramRuntime, chat_id: int) -> AsyncIterator[None]:
    """Show "typing…" in the chat while the body runs, so a slow reply doesn't look
    like silence. A failure to show it never stops the reply."""

    async def keep_typing() -> None:
        while True:
            try:
                await runtime.client.send_typing(chat_id)
            except Exception as exc:
                log.info("telegram: couldn't show typing: %s", type(exc).__name__)
            await asyncio.sleep(TYPING_EVERY)

    task = asyncio.create_task(keep_typing())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def _undo_key(chat_id: int, message_id: int) -> str:
    return f"undo-expire:{chat_id}:{message_id}"


async def _send(runtime: TelegramRuntime, chat_id: int, replies: list[Reply]) -> None:
    for reply in replies:
        if link := open_in_nexus(reply.views, runtime.settings.public_origin):
            reply = replace(reply, buttons=[*reply.buttons, [Button(*link)]])
        message_id = await runtime.client.send_message(chat_id, reply.text, reply.buttons or None)
        if message_id is not None:
            await _expire_undo_later(runtime, chat_id, message_id, reply.buttons)


async def _expire_undo_later(
    runtime: TelegramRuntime, chat_id: int, message_id: int, buttons: list[list[Button]]
) -> None:
    """Queue taking Undo off a message that shows it (see ``UNDO_FOR``)."""
    if not any(is_undo(b) for row in buttons for b in row):
        return
    keep = [[b for b in row if not is_undo(b)] for row in buttons]
    async with runtime.uow() as tx:
        await tx.jobs.enqueue(
            UNDO_EXPIRE,
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "keep": [[{"label": b.label, "data": b.data} for b in row] for row in keep if row],
            },
            dedupe_key=_undo_key(chat_id, message_id),
            run_at=runtime.clock() + UNDO_FOR,
        )
        await tx.commit()


async def _settle(
    runtime: TelegramRuntime, chat_id: int, message: dict[str, Any], replies: list[Reply]
) -> bool:
    """Put the answer to a question where the question was, so the chat keeps one line
    for it, or take the question away. False when there's nothing to settle or Telegram
    refuses (a message over 48 hours old can't be deleted): the reply is then sent."""
    if len(replies) != 1 or replies[0].answered is None or message.get("message_id") is None:
        return False
    [reply] = replies
    message_id = int(message["message_id"])
    if reply.answered == "remove":
        try:
            await runtime.client.delete_message(chat_id, message_id)
            return True
        except (TelegramError, httpx.HTTPError) as exc:
            log.info("telegram: couldn't delete an answered question: %s", exc)
    text = reply.text
    # A question that opens with 📧 gets ✅ in its place; one without emoji stays without.
    if reply.answered == "replace" and str(message.get("text") or "").startswith("📧"):
        text = text if "✅" in text else f"✅ {text}"
    try:
        await runtime.client.edit_text(chat_id, message_id, text, reply.buttons)
    except (TelegramError, httpx.HTTPError) as exc:
        log.info("telegram: couldn't replace an answered question: %s", exc)
        return False
    await _expire_undo_later(runtime, chat_id, message_id, reply.buttons)
    return True


def kept_buttons(payload: dict[str, Any]) -> list[list[Button]]:
    """The buttons an Undo-expiry job leaves on its message."""
    return [
        [Button(str(b["label"]), str(b["data"])) for b in row] for row in payload.get("keep") or []
    ]


async def handle_update(runtime: TelegramRuntime, update: dict[str, Any]) -> None:
    # Its log lines and events carry the update's trace, and the user's hash once known.
    # ``acting_as(None)``: the user the update turns out to be from is forgotten at its end.
    with (
        ops.scope(trace=f"tg-{update.get('update_id')}", channel="telegram"),
        acting.acting_as(None),
    ):
        await _handle_update(runtime, update)


async def _handle_update(runtime: TelegramRuntime, update: dict[str, Any]) -> None:
    chat_id: int | None = None
    try:
        if "callback_query" in update:
            # A failed press is told to the person where they pressed it.
            chat = ((update["callback_query"].get("message") or {}).get("chat")) or {}
            if chat.get("type") == "private" and chat.get("id") is not None:
                chat_id = int(chat["id"])
            await _callback(runtime, update["callback_query"])
            return
        message = update.get("message")
        if not isinstance(message, dict):
            return  # edits, channel posts, etc. are ignored
        chat = message.get("chat") or {}
        if chat.get("type") != "private":
            return
        chat_id = int(chat["id"])
        actor = await _actor(runtime, message.get("from") or {}, chat_id)
        if actor is None:
            ops.emit("access", "telegram", ok=False, reason="not allowed")
            await runtime.client.send_message(chat_id, PRIVATE)
            return
        ops.set_user(actor)
        acting.set_acting_user(actor)
        async with typing(runtime, chat_id):
            await _message(runtime, actor, chat_id, message)
    except Exception:
        log.exception("failed to handle telegram update %s", update.get("update_id"))
        if chat_id is not None:
            try:
                await runtime.client.send_message(chat_id, FAILED)
            except Exception:
                log.exception("could not report the failure to the user")


async def _message(
    runtime: TelegramRuntime, actor: UserId, chat_id: int, message: dict[str, Any]
) -> None:
    """A message from an allow-listed user: text, a command, a photo or a file."""
    ref = f"telegram:{chat_id}:{message.get('message_id')}"
    clip = _audio_of(message)
    if clip is not None:
        await _voice(runtime, actor, chat_id, message, clip, ref)
        return
    if message.get("photo") or message.get("document"):
        await _media(runtime, actor, chat_id, message, ref)
        return
    text = (message.get("text") or "").strip()
    if not text:
        await runtime.client.send_message(
            chat_id, "I can read text, voice notes, photos, screenshots and PDFs."
        )
        return
    replied = message.get("reply_to_message") or {}
    if not text.startswith("/") and _image_of(replied) is not None:
        # A question about an earlier photo: look at it again, with the question.
        await _images(runtime, actor, chat_id, [replied], text, ref)
        return
    command = text.split()[0].split("@")[0]
    args = text.split()[1:]
    sender = int((message.get("from") or {}).get("id") or 0)
    if command == "/app" and args:  # "/app XXXX-XXXX": approve an app sign-in
        await _device_request(runtime, actor, chat_id, sender, " ".join(args))
        return
    if command == "/start" and args and args[0].lower().startswith("app-"):
        await _device_request(runtime, actor, chat_id, sender, args[0][4:])
        return
    if command == "/app":
        await _open_app(runtime, chat_id)
        return
    if command == "/invite":
        await runtime.client.send_message(chat_id, await _invite(runtime, actor))
        return
    if command == "/web":
        # No link preview: Telegram's fetch of the link would spend it before the tap.
        await runtime.client.send_message(chat_id, await _web_link(runtime, actor), preview=False)
        return
    if command in {"/start", "/menu", "/help"}:
        action = "start" if command == "/start" else "menu"
        await _send(runtime, chat_id, await runtime.service.quick_action(actor, action))
        return
    forwarded = any(message.get(name) for name in FORWARD_FIELDS)
    with marked(forwarded):  # a forwarded message is not the user's own words (see agent.forwarded)
        replies = await runtime.service.handle_text(actor, text, ref)
    await _send(runtime, chat_id, replies)


APP_LABEL = "Open Nexus"


async def _open_app(runtime: TelegramRuntime, chat_id: int) -> None:
    origin = runtime.settings.public_origin
    if origin is None:
        await runtime.client.send_message(chat_id, "The web app isn't set up yet.")
        return
    await runtime.client.send_app_button(
        chat_id,
        "Your dashboard and ledger. It opens here in Telegram, already signed in.",
        APP_LABEL,
        f"{origin}/app",
    )


async def _invite(runtime: TelegramRuntime, actor: UserId) -> str:
    origin = runtime.settings.public_origin
    if origin is None:
        return "The web app isn't set up yet."
    try:
        issued = await create_invite(runtime.uow(), actor, now=utcnow())
    except Forbidden:
        return "Only the owner can invite people."
    return (
        "Invite link for the web app (single use, expires in 24 hours):\n"
        f"{origin}/invite/{issued.token}"
    )


WEB_LINK_TOO_OFTEN = "That's a few sign-in links already. Try again in a while."


async def _web_link(runtime: TelegramRuntime, actor: UserId) -> str:
    """A one-tap link that signs this person in on any browser (single use, 5 minutes)."""
    origin = runtime.settings.public_origin
    if origin is None:
        return "The web app isn't set up yet."
    if not runtime.limits.allow("web_link", actor):
        return WEB_LINK_TOO_OFTEN
    try:
        token = await issue_login_link(runtime.uow(), actor, now=runtime.clock())
    except Forbidden:
        return f"{NO_WEB_ACCESS.capitalize()}. Ask the owner for a link."
    return (
        "Sign-in link for the web app (single use, expires in 5 minutes). "
        "Open it in the browser you want to sign in on:\n"
        f"{origin}/login/link/{token}"
    )


DEVICE_REFUSED = "That code didn't work. Check it and try again, or ask the app for a new one."
DEVICE_TOO_OFTEN = "That's a few codes already. Try again in a while."
DEVICE_PREFIX = ("devy:", "devn:")


async def _device_request(
    runtime: TelegramRuntime, actor: UserId, chat_id: int, sender: int, raw_code: str
) -> None:
    """Someone says they're signing in to the app with this code. Nothing is approved yet:
    they are asked, with a warning, and only their own Yes (see ``_device_answer``) counts.
    An unknown, expired, used or malformed code all get the same refusal."""
    if not runtime.limits.allow("device_claim", actor):
        await runtime.client.send_message(chat_id, DEVICE_TOO_OFTEN)
        return
    if not await has_web_access(runtime.uow(), actor):
        await runtime.client.send_message(
            chat_id, f"{NO_WEB_ACCESS.capitalize()}. Ask the owner for a link."
        )
        return
    code = runtime.devices.claim(raw_code, sender)
    ops.emit("access", "device_claim", ok=code is not None)
    if code is None:
        await runtime.client.send_message(chat_id, DEVICE_REFUSED)
        return
    shown = display_code(code)
    await runtime.client.send_message(
        chat_id,
        f"Someone asked to sign in to Nexus with code {shown}. "
        "Only say yes if you're signing in on your own phone right now.",
        [[Button("Yes, sign in", f"devy:{code}"), Button("No", f"devn:{code}")]],
    )


async def _device_answer(
    runtime: TelegramRuntime, actor: UserId, chat_id: int, sender: int, data: str, message_id: Any
) -> None:
    """The Yes / No under the question above. Approval needs the very Telegram user who sent
    the code, and still web access."""
    code = data[5:]
    if isinstance(message_id, int):
        try:
            await runtime.client.clear_buttons(chat_id, message_id)
        except TelegramError as exc:  # already cleared, or too old to edit
            log.info("telegram: couldn't clear buttons: %s", exc)
    if data.startswith("devn:"):
        runtime.devices.deny(code, sender)
        await runtime.client.send_message(chat_id, "Cancelled. Nobody was signed in.")
        return
    approved = await has_web_access(runtime.uow(), actor) and runtime.devices.approve(
        code, sender, actor
    )
    ops.emit("access", "device_approve", ok=approved)
    await runtime.client.send_message(
        chat_id,
        "Done. You can go back to the app." if approved else DEVICE_REFUSED,
    )


def _image_of(message: dict[str, Any]) -> dict[str, Any] | None:
    """The largest readable size of a message's photo, or its image file."""
    if photos := message.get("photo"):
        fitting = [p for p in photos if int(p.get("file_size") or 0) <= MAX_DOWNLOAD]
        if not fitting:
            return None
        best = max(fitting, key=lambda p: int(p.get("width", 0)) * int(p.get("height", 0)))
        return {**best, "mime_type": "image/jpeg"}
    document = message.get("document") or {}
    if document.get("mime_type") in IMAGE_TYPES:
        return document
    return None


def _audio_of(message: dict[str, Any]) -> dict[str, Any] | None:
    """The voice note, audio file or audio document a message carries, if any."""
    if voice := message.get("voice"):
        return {"mime_type": "audio/ogg", **voice}  # Telegram voice notes are Opus in Ogg
    if audio := message.get("audio"):
        return dict(audio)
    document = message.get("document") or {}
    if str(document.get("mime_type") or "").startswith("audio/"):
        return dict(document)
    return None


async def _voice(
    runtime: TelegramRuntime,
    actor: UserId,
    chat_id: int,
    message: dict[str, Any],
    clip: dict[str, Any],
    ref: str,
) -> None:
    """A voice note: refused if too long, too big or not audio we read, before it is
    downloaded; otherwise heard and handled like typed text (a forwarded one as quoted
    material). The recording isn't kept."""
    send = runtime.client.send_message
    if not runtime.service.hears_voice:
        await send(chat_id, speech_rules.NOT_SET_UP)
        return
    mime = str(clip.get("mime_type") or "")
    if speech_rules.audio_format(mime) is None:
        await send(chat_id, speech_rules.UNSUPPORTED)
        return
    too_long = int(clip.get("duration") or 0) > speech_rules.MAX_SECONDS
    if too_long or int(clip.get("file_size") or 0) > speech_rules.MAX_BYTES:
        await send(chat_id, speech_rules.TOO_LONG)
        return
    data = await runtime.client.download(str(clip["file_id"]))
    if len(data) > speech_rules.MAX_BYTES:
        await send(chat_id, speech_rules.TOO_LONG)
        return
    forwarded = any(message.get(name) for name in FORWARD_FIELDS)
    try:
        replies = await runtime.service.handle_voice(actor, data, mime, ref, forwarded=forwarded)
    except RateLimited as exc:
        await send(chat_id, str(exc))
        return
    finally:
        del data
    await _send(runtime, chat_id, replies)


async def _media(
    runtime: TelegramRuntime, actor: UserId, chat_id: int, message: dict[str, Any], ref: str
) -> None:
    document = message.get("document") or {}
    if document and int(document.get("file_size") or 0) > MAX_DOWNLOAD:
        await runtime.client.send_message(chat_id, "That file is too large.")
        return
    if document.get("mime_type") == PDF:
        data = await runtime.client.download(document["file_id"])
        name = str(document.get("file_name") or "document.pdf")
        replies = await runtime.service.handle_pdf(actor, data, name, message.get("caption"), ref)
        await _send(runtime, chat_id, replies)
        return
    if _image_of(message) is None:
        too_big = bool(message.get("photo"))
        await runtime.client.send_message(
            chat_id, "That photo is too large." if too_big else UNREADABLE_FILE
        )
        return
    group = message.get("media_group_id")
    if group is None:
        await _images(runtime, actor, chat_id, [message], message.get("caption"), ref)
        return
    # One photo of an album: the first to arrive waits for the rest and handles them
    # all together (the caption is on only one of them).
    key = f"{chat_id}:{group}"
    if key in _albums:
        _albums[key].append(message)
        return
    _albums[key] = [message]
    try:
        await asyncio.sleep(ALBUM_WAIT)
    finally:
        album = _albums.pop(key, [message])
    caption = next((m.get("caption") for m in album if m.get("caption")), None)
    readable = [m for m in album if _image_of(m) is not None]
    await _images(runtime, actor, chat_id, readable, caption, ref)


async def _images(
    runtime: TelegramRuntime,
    actor: UserId,
    chat_id: int,
    messages: list[dict[str, Any]],
    caption: str | None,
    ref: str,
) -> None:
    pictures: list[Picture] = []
    for message in messages:
        found = _image_of(message)
        if found is None:
            continue
        data = await runtime.client.download(found["file_id"])
        # Keyed by the image itself, so resending the same photo isn't logged twice.
        unique = found.get("file_unique_id") or f"{ref}:{len(pictures)}"
        pictures.append(Picture(data, str(found["mime_type"]), f"telegram-photo:{unique}"))
    if not pictures:
        await runtime.client.send_message(chat_id, UNREADABLE_FILE)
        return
    replies = await runtime.service.handle_images(actor, pictures, caption, ref)
    await _send(runtime, chat_id, replies)


async def _callback(runtime: TelegramRuntime, query: dict[str, Any]) -> None:
    message = query.get("message") or {}
    chat = message.get("chat") or {}
    if chat.get("type") != "private":
        return
    chat_id = int(chat["id"])
    # Telegram refuses to answer a press that's too old (after a restart or a slow
    # turn). That only stops the button's spinner: the press is still handled.
    try:
        await runtime.client.answer_callback(str(query["id"]))
    except TelegramError as exc:
        log.info("telegram: couldn't answer a button press: %s", exc)
    actor = await _actor(runtime, query.get("from") or {}, chat_id)
    if actor is None:
        return
    ops.set_user(actor)
    acting.set_acting_user(actor)
    data = str(query.get("data") or "")
    if data.startswith(DEVICE_PREFIX):
        sender = (query.get("from") or {}).get("id")
        if isinstance(sender, int):
            await _device_answer(runtime, actor, chat_id, sender, data, message.get("message_id"))
        return
    # One-shot buttons: take them off the message once pressed, and drop the job that would
    # later put the rest back without Undo. Undo alone comes off, the rest stay.
    shown = _keyboard_of(message)
    message_id = int(message["message_id"]) if message.get("message_id") is not None else None
    taken_off = False
    if message_id is not None and (data.startswith(ONE_SHOT) or _is_undo(data)):
        left = (
            [] if data.startswith(ONE_SHOT) else [[b for b in r if b.data != data] for r in shown]
        )
        left = [row for row in left if row]
        try:
            if left:
                await runtime.client.set_buttons(chat_id, message_id, left)
            else:
                await runtime.client.clear_buttons(chat_id, message_id)
            taken_off = True
        except TelegramError as exc:  # already cleared, or too old to edit
            log.info("telegram: couldn't clear buttons: %s", exc)
        async with runtime.uow() as tx:
            await tx.jobs.cancel(_undo_key(chat_id, message_id))
            await tx.commit()
    async with typing(runtime, chat_id):
        try:
            replies = await runtime.service.press(actor, data)
        except Exception:
            log.exception("failed to handle a telegram button press")
            await _tap_failed(runtime, chat_id, message_id, shown, restore=taken_off)
            return
        if not await _settle(runtime, chat_id, message, replies):
            await _send(runtime, chat_id, replies)


def _is_undo(data: str) -> bool:
    """A press of one reply's Undo (not the menu's "undo my last change")."""
    return data.startswith(UNDO_PREFIX)


def _keyboard_of(message: dict[str, Any]) -> list[list[Button]]:
    """The buttons a message had when it was pressed, as Telegram reports them."""
    rows = (message.get("reply_markup") or {}).get("inline_keyboard") or []
    shown: list[list[Button]] = []
    for row in rows:
        buttons = []
        for b in row if isinstance(row, list) else []:
            data = b.get("callback_data") or (f"{LINK}{b['url']}" if b.get("url") else None)
            if b.get("text") and data:
                buttons.append(Button(str(b["text"]), str(data)))
        if buttons:
            shown.append(buttons)
    return shown


async def _tap_failed(
    runtime: TelegramRuntime,
    chat_id: int,
    message_id: int | None,
    shown: list[list[Button]],
    *,
    restore: bool,
) -> None:
    """A press that raised: put its buttons back (so it can be tried again) and say so."""
    if restore and message_id is not None and shown:
        try:
            await runtime.client.set_buttons(chat_id, message_id, shown)
            await _expire_undo_later(runtime, chat_id, message_id, shown)
        except Exception:
            log.exception("could not put a message's buttons back")
    try:
        await runtime.client.send_message(chat_id, FAILED_TAP)
    except Exception:
        log.exception("could not tell the user a button failed")
