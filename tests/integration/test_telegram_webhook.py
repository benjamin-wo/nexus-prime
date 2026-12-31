"""The Telegram webhook through the real app, with a fake Bot API and model."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.agent.receipts import ReceiptDraft
from nexus.agent.service import Button, Reply
from nexus.application import email as email_cases
from nexus.application import salary as salary_cases
from nexus.application import voice as voice_cases
from nexus.application.ports import LedgerQuery
from nexus.application.transactions import list_ledger
from nexus.application.users import find_telegram_user
from nexus.channels.telegram import webhook
from nexus.channels.telegram.client import TelegramError
from nexus.domain.money import Money
from nexus.domain.planning import PayRule
from nexus.infra.db.tables import jobs
from nexus.jobs.handlers import build_handlers
from nexus.main import Overrides, create_app
from nexus.settings import Settings
from tests.fakes import (
    NOW,
    FakeMailbox,
    FakeRates,
    FakeReceipts,
    FakeTelegram,
    ScriptedModel,
    call,
    fake_email,
    models,
    say,
    scripted,
    undo_data,
)
from tests.integration.conftest import UowFactory
from tests.integration.test_email import connect, sweep

pytestmark = pytest.mark.integration

OWNER = 555
UNDO = Button("Undo", "act:undo:r1")  # any Undo, for tests that only need one on a message
SECRET = "hook-secret"
HEADERS = {"X-Telegram-Bot-Api-Secret-Token": SECRET}


class Bot:
    def __init__(
        self,
        client: AsyncClient,
        telegram: FakeTelegram,
        model: ScriptedModel,
        runtime: webhook.TelegramRuntime,
    ) -> None:
        self.client = client
        self.runtime = runtime
        self.telegram = telegram
        self.model = model
        self._next = 1

    async def post(self, update: dict[str, Any], headers: dict[str, str] = HEADERS) -> int:
        response = await self.client.post("/telegram/webhook", json=update, headers=headers)
        return response.status_code

    def update(self, **body: Any) -> dict[str, Any]:
        self._next += 1
        return {"update_id": self._next, **body}

    def text(self, text: str, sender: int = OWNER, chat_type: str = "private") -> dict[str, Any]:
        return self.update(
            message={
                "message_id": self._next,
                "from": {"id": sender},
                "chat": {"id": sender, "type": chat_type},
                "text": text,
            }
        )

    def press(
        self,
        data: str,
        sender: int = OWNER,
        message_id: int = 77,
        buttons: list[list[dict[str, str]]] | None = None,
    ) -> dict[str, Any]:
        """A button press; ``buttons`` are the message's inline keyboard as Telegram reports it."""
        message: dict[str, Any] = {
            "message_id": message_id,
            "chat": {"id": sender, "type": "private"},
        }
        if buttons is not None:
            message["reply_markup"] = {"inline_keyboard": buttons}
        return self.update(
            callback_query={
                "id": f"cb{self._next}",
                "from": {"id": sender},
                "data": data,
                "message": message,
            }
        )


def settings(url: str, **extra: Any) -> Settings:
    return Settings(
        _env_file=None,
        database_url=url,
        telegram_bot_token="123:fake",
        telegram_webhook_secret=SECRET,
        admin_telegram_chat_id=OWNER,
        default_timezone="UTC",
        **extra,
    )


@pytest.fixture
def model() -> ScriptedModel:
    return scripted()


@pytest.fixture
async def bot(
    engine: AsyncEngine, empty_database_url: str, model: ScriptedModel
) -> AsyncIterator[Bot]:
    telegram = FakeTelegram(files={"big": b"jpeg-bytes"})
    receipts = FakeReceipts(ReceiptDraft(is_receipt=True, amount="9.90", merchant="Cheers"))
    app = create_app(
        settings(empty_database_url),
        Overrides(
            models=models(model),
            receipts=receipts,
            telegram=telegram,
            checkpointer=InMemorySaver(),
            clock=lambda: NOW,
        ),
    )
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield Bot(client, telegram, model, app.state.telegram)


async def test_rejects_requests_without_the_secret(bot: Bot) -> None:
    assert await bot.post(bot.text("hi"), headers={}) == 401
    assert await bot.post(bot.text("hi"), headers={"X-Telegram-Bot-Api-Secret-Token": "no"}) == 401
    assert bot.telegram.sent == []
    bad = await bot.client.post("/telegram/webhook", content=b"{nope", headers=HEADERS)
    assert bad.status_code == 400


async def test_disabled_without_a_token(engine: AsyncEngine, empty_database_url: str) -> None:
    app = create_app(Settings(_env_file=None, database_url=empty_database_url))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            response = await client.post(
                "/telegram/webhook", json={"update_id": 1}, headers=HEADERS
            )
    assert response.status_code == 404


async def test_strangers_and_groups_are_not_served(bot: Bot, uow: UowFactory) -> None:
    assert await bot.post(bot.text("coffee 5", sender=999)) == 200
    assert [s.text for s in bot.telegram.sent] == ["This is a private assistant."]
    assert await find_telegram_user(uow(), 999) is None
    assert await bot.post(bot.text("coffee 5", chat_type="group")) == 200
    assert len(bot.telegram.sent) == 1
    assert bot.telegram.typing == []  # nothing shows a stranger Nexus is working


async def test_text_round_trip_and_replayed_update(
    bot: Bot, model: ScriptedModel, uow: UowFactory
) -> None:
    model.script += [call("log_expense", amount="4.20", merchant="Kopi"), say("Logged 4.20.")]
    update = bot.text("kopi 4.20")
    assert await bot.post(update) == 200
    assert await bot.post(update) == 200  # Telegram redelivers; handled once
    assert [(s.chat_id, s.text) for s in bot.telegram.sent] == [(OWNER, "Logged 4.20.")]
    assert bot.telegram.typing == [OWNER]  # "typing…" while the reply was worked out
    owner = await find_telegram_user(uow(), OWNER)
    assert owner is not None and owner.role.value == "owner"
    assert (await list_ledger(uow(), owner.id, LedgerQuery())).total == 1


async def test_confirmation_buttons(bot: Bot, model: ScriptedModel, uow: UowFactory) -> None:
    model.script += [call("log_expense", amount="30", merchant="Taxi"), say("Logged.")]
    await bot.post(bot.text("taxi 30"))
    owner = await find_telegram_user(uow(), OWNER)
    assert owner is not None
    tx = (await list_ledger(uow(), owner.id, LedgerQuery())).items[0]

    model.script += [call("delete_transaction", transaction_id=str(tx.id)), say("Deleted.")]
    await bot.post(bot.text("delete the taxi"))
    prompt = bot.telegram.sent[-1]
    assert prompt.text.startswith("Delete ")
    assert prompt.buttons is not None
    confirm = prompt.buttons[0][0].data
    assert all(len(b.data.encode()) <= 64 for row in prompt.buttons for b in row)

    typed = len(bot.telegram.typing)
    await bot.post(bot.press(confirm))
    assert bot.telegram.sent[-1].text == "Deleted."
    assert len(bot.telegram.typing) == typed + 1  # a press shows it too
    assert bot.telegram.cleared == [(OWNER, 77)]
    assert bot.telegram.answered
    assert (await list_ledger(uow(), owner.id, LedgerQuery())).total == 0


async def test_menu_and_quick_actions(bot: Bot) -> None:
    await bot.post(bot.text("/start"))
    menu = bot.telegram.sent[-1]
    assert menu.buttons is not None
    assert {b.data for row in menu.buttons for b in row} >= {"qa:summary", "act:undo-last"}
    await bot.post(bot.press("qa:help"))
    assert bot.telegram.sent[-1].text.startswith("Just tell me")


async def test_start_welcomes_and_help_has_the_tagline(bot: Bot) -> None:
    await bot.post(bot.text("/start"))
    welcome = bot.telegram.sent[-1]
    assert welcome.text.startswith("Hi, I'm Nexus") and "Just ask me" in welcome.text
    assert welcome.buttons is not None
    await bot.post(bot.text("/menu"))
    assert bot.telegram.sent[-1].text == "What would you like to do?"
    await bot.post(bot.press("qa:help"))
    assert "Just ask Nexus" in bot.telegram.sent[-1].text


async def test_an_old_button_press_still_works(bot: Bot) -> None:
    # Telegram won't answer a press that's too old; the press is handled anyway.
    await bot.post(bot.text("/start"))
    bot.telegram.stale_presses = True
    await bot.post(bot.press("qa:help"))
    assert bot.telegram.sent[-1].text.startswith("Just tell me")
    assert bot.telegram.answered == []


async def test_receipt_photo(bot: Bot, uow: UowFactory) -> None:
    photo = bot.update(
        message={
            "message_id": 5,
            "from": {"id": OWNER},
            "chat": {"id": OWNER, "type": "private"},
            "photo": [
                {"file_id": "small", "file_unique_id": "u", "width": 90, "height": 90},
                {"file_id": "big", "file_unique_id": "u", "width": 1200, "height": 1600},
            ],
        }
    )
    await bot.post(photo)
    prompt = bot.telegram.sent[-1]
    assert prompt.text == "Log 9.90 SGD at Cheers on 2026-09-28 from this receipt?"
    assert prompt.buttons is not None
    await bot.post(bot.press(prompt.buttons[0][0].data))
    assert bot.telegram.sent[-1].text.startswith("Logged from receipt")


async def test_failures_are_reported_not_swallowed(bot: Bot, model: ScriptedModel) -> None:
    model.script += [ValueError("boom")]
    await bot.post(bot.text("coffee 3"))
    assert bot.telegram.sent[-1].text.startswith("Sorry, I can't reach the AI model")


async def undo_jobs(engine: AsyncEngine) -> list[Any]:
    async with engine.connect() as db:
        query = select(jobs.c.dedupe_key, jobs.c.payload, jobs.c.run_at).where(
            jobs.c.kind == webhook.UNDO_EXPIRE
        )
        return list(await db.execute(query))


async def test_the_undo_button_comes_off_after_a_few_minutes(
    bot: Bot, model: ScriptedModel, engine: AsyncEngine, uow: UowFactory
) -> None:
    model.script += [call("log_expense", amount="4.20", merchant="Kopi"), say("Logged 4.20.")]
    await bot.post(bot.text("kopi 4.20"))
    reply = bot.telegram.sent[-1]
    undo_data(reply)
    [job] = await undo_jobs(engine)
    message_id = 1000 + len(bot.telegram.sent)
    assert job.dedupe_key == f"undo-expire:{OWNER}:{message_id}"
    assert job.run_at == NOW + timedelta(minutes=5)

    await build_handlers(uow, bot.telegram, FakeRates(), lambda: NOW)[webhook.UNDO_EXPIRE](
        job.payload
    )
    assert bot.telegram.edited == [(OWNER, message_id, [])]


async def test_other_buttons_stay_and_a_pressed_one_cancels_the_expiry(
    bot: Bot, engine: AsyncEngine, uow: UowFactory
) -> None:
    offer = Button("Yes, always", "rule:abc:y")
    await webhook._send(bot.runtime, OWNER, [Reply("Moved.", [[offer], [UNDO]])])
    [job] = await undo_jobs(engine)
    handlers = build_handlers(uow, bot.telegram, FakeRates(), lambda: NOW)
    await handlers[webhook.UNDO_EXPIRE](job.payload)
    assert bot.telegram.edited[-1][2] == [[offer]]  # only Undo is taken off

    await webhook._send(bot.runtime, OWNER, [Reply("Moved.", [[offer], [UNDO]])])
    message_id = 1000 + len(bot.telegram.sent)
    assert len(await undo_jobs(engine)) == 2
    await bot.post(bot.press("rule:abc:n", message_id=message_id))
    assert (OWNER, message_id) in bot.telegram.cleared
    # The one still queued is the first message's; the pressed message's is gone.
    assert [j.dedupe_key for j in await undo_jobs(engine)] == [job.dedupe_key]


async def test_a_failed_button_press_is_told_and_its_buttons_come_back(
    bot: Bot, model: ScriptedModel, engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    keyboard = [
        [{"text": "Undo", "callback_data": "act:undo:r1"}],
        [{"text": "Open space", "url": "https://nexus.example/spaces/1"}],
    ]

    async def broken(actor: object, data: str) -> list[Reply]:
        raise RuntimeError("boom")

    monkeypatch.setattr(bot.runtime.service, "press", broken)
    assert await bot.post(bot.press("act:undo:r1", buttons=keyboard)) == 200
    # The person is told, in the chat where they pressed.
    assert bot.telegram.sent[-1].text == webhook.FAILED_TAP
    assert bot.telegram.sent[-1].chat_id == OWNER
    # The buttons the press took off are back, link and all, so it can be tried again.
    chat_id, message_id, restored = bot.telegram.edited[-1]
    assert (chat_id, message_id) == (OWNER, 77)
    assert [[(b.label, b.data) for b in row] for row in restored] == [
        [("Undo", "act:undo:r1")],
        [("Open space", "url:https://nexus.example/spaces/1")],
    ]
    assert [j.dedupe_key for j in await undo_jobs(engine)] == [f"undo-expire:{OWNER}:77"]

    # And the same press works once the cause is gone.
    monkeypatch.undo()
    await bot.post(bot.press("qa:help"))
    assert bot.telegram.sent[-1].text.startswith("Just tell me")


async def test_a_one_shot_button_that_fails_comes_back_too(
    bot: Bot, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(actor: object, data: str) -> list[Reply]:
        raise RuntimeError("boom")

    monkeypatch.setattr(bot.runtime.service, "press", broken)
    keyboard = [[{"text": "Yes, always", "callback_data": "rule:abc:y"}]]
    await bot.post(bot.press("rule:abc:y", buttons=keyboard))
    assert (OWNER, 77) in bot.telegram.cleared  # taken off while it was handled
    assert bot.telegram.edited[-1][2] == [[Button("Yes, always", "rule:abc:y")]]
    assert bot.telegram.sent[-1].text == webhook.FAILED_TAP


async def test_a_press_that_fails_before_it_is_handled_is_told_too(
    bot: Bot, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*args: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(webhook, "_actor", broken)
    assert await bot.post(bot.press("qa:help")) == 200
    assert bot.telegram.sent[-1].text == webhook.FAILED


async def test_pressing_undo_takes_off_only_the_undo(
    bot: Bot, model: ScriptedModel, engine: AsyncEngine, uow: UowFactory
) -> None:
    model.script += [call("log_expense", amount="4.20", merchant="Kopi"), say("Logged 4.20.")]
    await bot.post(bot.text("kopi 4.20"))
    reply = bot.telegram.sent[-1]
    undo = undo_data(reply)
    message_id = 1000 + len(bot.telegram.sent)
    keyboard = [
        [{"text": "Undo", "callback_data": undo}],
        [{"text": "Open space", "url": "https://nexus.example/spaces/1"}],
    ]
    await bot.post(bot.press(undo, message_id=message_id, buttons=keyboard))
    assert bot.telegram.sent[-1].text.startswith("Undone: ")
    assert bot.telegram.edited[-1] == (
        OWNER,
        message_id,
        [[Button("Open space", "url:https://nexus.example/spaces/1")]],
    )
    assert await undo_jobs(engine) == []  # no timer left to put Undo back
    owner = await find_telegram_user(uow(), OWNER)
    assert owner is not None
    assert (await list_ledger(uow(), owner.id, LedgerQuery())).total == 0

    # A second tap on the same Undo (a stale client) changes nothing more.
    await bot.post(bot.press(undo, message_id=message_id))
    assert bot.telegram.sent[-1].text == "That is already undone."


async def receipt_questions(bot: Bot, uow: UowFactory, count: int = 1) -> list[str]:
    """Receipts from email waiting for the owner's answer: their ids."""
    await bot.post(bot.text("/start"))
    owner = await find_telegram_user(uow(), OWNER)
    assert owner is not None
    mailbox = FakeMailbox(
        {
            f"m{n}": fake_email(f"m{n}", "Receipt", f"Merchant: Shop {n}\nTotal: {n}.50")
            for n in range(1, count + 1)
        }
    )
    connection = await connect(uow, owner, mailbox)
    await sweep(uow, owner, mailbox, connection, at=NOW + timedelta(minutes=1))
    overview = await email_cases.overview(uow(), owner.id, now=NOW)
    bot.telegram.sent.clear()
    return [str(e.id) for e in sorted(overview.emails, key=lambda e: e.provider_message_id)]


def answer(bot: Bot, data: str, text: str, message_id: int = 77) -> dict[str, Any]:
    """A press on a receipt question, whose words Telegram sends along."""
    update = bot.press(data, message_id=message_id)
    update["callback_query"]["message"]["text"] = text
    return update


async def test_logging_a_receipt_turns_its_question_into_the_result(
    bot: Bot, uow: UowFactory, engine: AsyncEngine
) -> None:
    [first] = await receipt_questions(bot, uow)
    await bot.post(answer(bot, f"email:log:{first}", "📧 From your email. Log it?"))
    [(chat_id, message_id, text, buttons)] = bot.telegram.texts
    assert (chat_id, message_id) == (OWNER, 77)
    assert text.startswith("✅ ") and "1.50" in text and "Shop 1" in text
    assert [b.data.startswith("act:undo:") for row in buttons for b in row] == [True]
    assert bot.telegram.sent == [] and bot.telegram.deleted == []
    # Undo comes off this message after a few minutes, as it does off a new one.
    [job] = await undo_jobs(engine)
    assert (job.payload["message_id"], job.payload["keep"]) == (77, [])

    # A second tap says so in a message of its own: the result keeps its words and its Undo.
    await bot.post(answer(bot, f"email:log:{first}", "📧 From your email. Log it?"))
    assert [s.text for s in bot.telegram.sent] == ["That email is already logged."]
    assert len(bot.telegram.texts) == 1


async def test_a_question_without_emoji_gets_none_in_its_result(bot: Bot, uow: UowFactory) -> None:
    [first] = await receipt_questions(bot, uow)
    await bot.post(answer(bot, f"email:log:{first}", "Email: 1.50 SGD. Log it?"))
    assert "✅" not in bot.telegram.texts[0][2]


async def test_skipping_a_receipt_takes_its_question_away(bot: Bot, uow: UowFactory) -> None:
    first, second = await receipt_questions(bot, uow, 2)
    await bot.post(answer(bot, f"email:skip:{first}", "📧 Log it?", message_id=81))
    assert bot.telegram.deleted == [(OWNER, 81)]
    assert bot.telegram.sent == [] and bot.telegram.texts == []

    # Telegram won't delete one over 48 hours old: it says it was skipped instead.
    bot.telegram.too_old_to_delete = True
    await bot.post(answer(bot, f"email:skip:{second}", "📧 Log it?", message_id=82))
    assert bot.telegram.texts == [(OWNER, 82, "Skipped. Nothing was logged.", [])]
    assert bot.telegram.sent == []


async def test_an_answer_telegram_wont_put_in_place_is_sent(bot: Bot, uow: UowFactory) -> None:
    first, second = await receipt_questions(bot, uow, 2)
    bot.telegram.stale_presses = True
    await bot.post(answer(bot, f"email:log:{first}", "📧 Log it?"))
    await bot.post(answer(bot, f"email:skip:{second}", "📧 Log it?"))
    logged, skipped = bot.telegram.sent
    assert "Shop 1" in logged.text and undo_data(logged)
    assert (skipped.text, skipped.buttons) == ("Skipped. Nothing was logged.", None)


async def test_a_reply_with_views_gets_one_open_in_nexus_link_button_and_no_card(
    bot: Bot,
) -> None:
    from nexus.agent.views import ViewKind, ViewRef

    seen = ViewRef(ViewKind.BUDGETS, "finance.budgets", {"month": "2026-09"}, True, "Budgets", {})
    settings = bot.runtime.settings.model_copy(update={"web_origin": "https://nexus.test"})
    runtime = replace(bot.runtime, settings=settings)  # the same bot, the web origin known
    await webhook._send(runtime, OWNER, [Reply("Your budgets.", views=(seen,))])
    sent = bot.telegram.sent[-1]
    assert sent.text == "Your budgets."  # the text stands alone
    assert sent.buttons == [[Button("Open in Nexus", "url:https://nexus.test/accounting/budgets")]]
    await webhook._send(runtime, OWNER, [Reply("Hi.")])
    assert bot.telegram.sent[-1].buttons is None


async def test_typing_is_shown_again_until_the_reply_and_never_stops_it(
    bot: Bot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(webhook, "TYPING_EVERY", 0.01)
    async with webhook.typing(bot.runtime, OWNER):
        await asyncio.sleep(0.05)  # a slow reply
    shown = len(bot.telegram.typing)
    assert shown >= 3
    await asyncio.sleep(0.03)
    assert len(bot.telegram.typing) == shown  # stopped with the reply

    async def broken(chat_id: int) -> None:
        raise TelegramError("sendChatAction failed")

    monkeypatch.setattr(bot.telegram, "send_typing", broken)
    async with webhook.typing(bot.runtime, OWNER):
        reply = "still sent"
    assert reply == "still sent"


async def test_a_direct_voice_gets_no_emoji_in_replies_or_templates(
    bot: Bot, model: ScriptedModel, uow: UowFactory
) -> None:
    model.script += [say("Hi.")]
    await bot.post(bot.text("hello"))
    owner = await find_telegram_user(uow(), OWNER)
    assert owner is not None
    await voice_cases.set_voice(uow(), owner.id, preset="direct", now=NOW)

    # A model reply that has emoji in it.
    model.script += [say("Dining Out's at 182.20 of 200 — 91% used ⚠️\n✅ Logged 2.20 🎉")]
    await bot.post(bot.text("kopi 2.20"))
    assert bot.telegram.sent[-1].text == "Dining Out's at 182.20 of 200 — 91% used\nLogged 2.20"

    # A template: the payday button's "Logged ... Enjoy payday! 🎉", in the direct wording.
    await salary_cases.set_schedule(uow(), owner, PayRule.MONTHLY_DAY, day=25, now=NOW)
    await salary_cases.set_baseline(uow(), owner, Money.of("5000", "SGD"), now=NOW)
    await bot.post(bot.press("salary:log:2026-10-23"))
    assert bot.telegram.sent[-1].text == "Logged: 5,000.00 SGD salary."
    assert undo_data(bot.telegram.sent[-1])
