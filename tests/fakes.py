"""Test doubles for the model, Telegram, receipt reading and exchange rates."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field

from nexus.agent.holdings_reader import ScreenshotHoldings, ScreenshotPosition
from nexus.agent.image_look import ImageLook, LookFailed
from nexus.agent.meal_reader import MealDraft
from nexus.agent.receipts import ReceiptDraft
from nexus.agent.service import Button
from nexus.agent.trip_reader import ShotEntry, ShotLeg, TripShot
from nexus.application.fx import Rate
from nexus.application.market import PriceSourceError
from nexus.application.places import PlacesError
from nexus.application.ports import MailboxGrant, MailboxRevoked, SpeechError, Transcript
from nexus.application.quotes import QuoteRateLimited, QuoteSourceError
from nexus.application.research import NewsSourceError
from nexus.application.routes import Leg, RoutesError
from nexus.application.weather import WeatherError
from nexus.channels.telegram.client import TelegramError
from nexus.domain.bookings import BookingDraft
from nexus.domain.directions import Option
from nexus.domain.email import ExpenseDraft, FetchedEmail, Screening
from nexus.domain.errors import InvalidInput
from nexus.domain.market import Bar, MarketStatus, Quote
from nexus.domain.news import EarningsDate, NewsItem
from nexus.domain.places import Circle, Period, Place, PlacePhoto, Point, Review
from nexus.domain.routes import Mode
from nexus.domain.weather import DayWeather, Spot
from nexus.infra.llm.factory import ChatModels

NOW = datetime(2026, 9, 28, 4, 0, tzinfo=UTC)  # noon in Singapore

type Step = AIMessage | Callable[[list[BaseMessage]], AIMessage] | Exception


def call(name: str, **args: Any) -> AIMessage:
    """A model turn that calls one tool."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call-{uuid4()}"}])


def say(text: str) -> AIMessage:
    return AIMessage(content=text)


class ScriptedModel(BaseChatModel):
    """Replies with a fixed script, one step per model call; records what it saw."""

    script: list[Any] = Field(default_factory=list)
    seen: list[list[BaseMessage]] = Field(default_factory=list)
    bound: list[set[str]] = Field(default_factory=list)  # each set of tools offered

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> Runnable[Any, Any]:
        names = {t["function"]["name"] for t in tools if isinstance(t, dict)}
        if names:  # with_structured_output binds a class; only tool lists count
            self.bound.append(names)
        return self

    def _next(self, messages: list[BaseMessage]) -> ChatResult:
        self.seen.append(list(messages))
        if not self.script:
            raise AssertionError("the model was called more times than scripted")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        message = step(messages) if callable(step) else step
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._next(messages)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._next(messages)


def scripted(*steps: Step) -> ScriptedModel:
    return ScriptedModel(script=list(steps), seen=[], bound=[])


def models(primary: BaseChatModel) -> ChatModels:
    return ChatModels(primary=primary, fallbacks=(), vision=None, description="scripted")


@dataclass
class FakeReceipts:
    draft: ReceiptDraft
    reads: int = 0

    categories: list[str] = field(default_factory=list)

    async def read(
        self,
        image: bytes,
        mime_type: str,
        caption: str | None,
        *,
        categories: Sequence[str] = (),
        today: date | None = None,
    ) -> ReceiptDraft:
        self.reads += 1
        self.categories = list(categories)
        return self.draft


@dataclass
class FakeMeals:
    """A meal reader that returns ``draft``, and counts the photos it was given."""

    draft: MealDraft
    reads: int = 0
    captions: list[str | None] = field(default_factory=list)

    async def read(
        self, image: bytes, mime_type: str, caption: str | None, *, today: date | None = None
    ) -> MealDraft:
        self.reads += 1
        self.captions.append(caption)
        return self.draft


@dataclass
class FailingReceipts:
    """A receipt reader whose model is down: every photo read raises."""

    reads: int = 0

    async def read(
        self,
        image: bytes,
        mime_type: str,
        caption: str | None,
        *,
        categories: Sequence[str] = (),
        today: date | None = None,
    ) -> ReceiptDraft:
        self.reads += 1
        raise TimeoutError


@dataclass
class FakeReceiptText:
    """Reads a receipt from a look's text: ``draft`` (None: the model fails)."""

    draft: ReceiptDraft | None
    texts: list[str] = field(default_factory=list)

    async def read_text(
        self,
        text: str,
        caption: str | None,
        *,
        categories: Sequence[str] = (),
        today: date | None = None,
    ) -> ReceiptDraft:
        self.texts.append(text)
        if self.draft is None:
            raise TimeoutError
        return self.draft


@dataclass
class Sent:
    chat_id: int
    text: str
    buttons: list[list[Button]] | None


@dataclass
class FakeTelegram:
    sent: list[Sent] = field(default_factory=list)
    answered: list[str] = field(default_factory=list)
    cleared: list[tuple[int, int]] = field(default_factory=list)
    edited: list[tuple[int, int, list[list[Button]]]] = field(default_factory=list)
    texts: list[tuple[int, int, str, list[list[Button]]]] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)
    app_buttons: list[tuple[int, str, str]] = field(default_factory=list)
    menu_button: tuple[str, str] | None = None
    stale_presses: bool = False  # Telegram refuses to answer or edit for old presses
    deleted: list[tuple[int, int]] = field(default_factory=list)
    too_old_to_delete: bool = False  # Telegram refuses to delete after 48 hours
    typing: list[int] = field(default_factory=list)  # chats shown "typing…"
    no_preview: list[int] = field(default_factory=list)  # indexes in sent sent without a preview

    async def send_message(
        self,
        chat_id: int,
        text: str,
        buttons: list[list[Button]] | None = None,
        *,
        preview: bool = True,
    ) -> int:
        self.sent.append(Sent(chat_id, text, buttons))
        if not preview:
            self.no_preview.append(len(self.sent) - 1)
        return 1000 + len(self.sent)  # the message id

    async def send_typing(self, chat_id: int) -> None:
        self.typing.append(chat_id)

    async def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        if self.stale_presses:
            raise TelegramError("answerCallbackQuery failed: query is too old")
        self.answered.append(callback_id)

    async def clear_buttons(self, chat_id: int, message_id: int) -> None:
        if self.stale_presses:
            raise TelegramError("editMessageReplyMarkup failed: message can't be edited")
        self.cleared.append((chat_id, message_id))

    async def set_buttons(self, chat_id: int, message_id: int, buttons: list[list[Button]]) -> None:
        self.edited.append((chat_id, message_id, buttons))

    async def edit_text(
        self, chat_id: int, message_id: int, text: str, buttons: list[list[Button]]
    ) -> None:
        if self.stale_presses:
            raise TelegramError("editMessageText failed: message can't be edited")
        self.texts.append((chat_id, message_id, text, buttons))

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        if self.stale_presses or self.too_old_to_delete:
            raise TelegramError("deleteMessage failed: message can't be deleted")
        self.deleted.append((chat_id, message_id))

    async def download(self, file_id: str) -> bytes:
        return self.files[file_id]

    async def bot_username(self) -> str:
        return "nexus_test_bot"

    async def send_app_button(self, chat_id: int, text: str, label: str, url: str) -> None:
        self.app_buttons.append((chat_id, label, url))

    async def set_menu_button(self, label: str, url: str) -> None:
        self.menu_button = (label, url)


@dataclass
class FakePrices:
    """Made-up daily closes per ticker: {symbol: {day: close}}. A ticker not listed
    is unknown; one in ``failing`` raises like a provider that's down."""

    closes: dict[str, dict[date, str]] = field(default_factory=dict)
    failing: set[str] = field(default_factory=set)
    asked: list[tuple[str, date, date]] = field(default_factory=list)
    # Dividends per share going ex on a day: {symbol: {day: amount}}.
    dividends: dict[str, dict[date, str]] = field(default_factory=dict)

    async def daily(self, symbol: str, start: date, end: date) -> list[Bar] | None:
        self.asked.append((symbol, start, end))
        if symbol in self.failing:
            raise PriceSourceError("HTTP 503")
        if symbol not in self.closes:
            return None
        paid = self.dividends.get(symbol, {})
        return [
            replace(bar(symbol, day, close), div_cash=Decimal(paid.get(day, "0")))
            for day, close in sorted(self.closes[symbol].items())
            if start <= day <= end
        ]


@dataclass
class FakeNews:
    """Made-up headlines and earnings dates per ticker."""

    headlines: dict[str, list[tuple[datetime, str]]] = field(default_factory=dict)
    earnings_days: dict[str, list[date]] = field(default_factory=dict)
    failing: set[str] = field(default_factory=set)
    asked: list[str] = field(default_factory=list)

    async def news(self, symbol: str, start: date, end: date) -> list[NewsItem]:
        self.asked.append(symbol)
        if symbol in self.failing:
            raise NewsSourceError("HTTP 500")
        return [
            NewsItem(
                symbol, f"{symbol}-{i}", text, "Wire", f"https://n.example/{symbol}/{i}", "", at
            )
            for i, (at, text) in enumerate(self.headlines.get(symbol, []))
            if start <= at.date() <= end
        ]

    async def earnings(self, symbol: str, start: date, end: date) -> list[EarningsDate]:
        return [
            EarningsDate(symbol, d, "after close")
            for d in self.earnings_days.get(symbol, [])
            if start <= d <= end
        ]


@dataclass
class FakeQuotes:
    """Made-up quotes per ticker, and the market's status. A ticker not listed has no
    quote; one in ``failing`` raises like a provider that's down; after
    ``limit_after`` quotes it answers 429. ``on_quote`` runs on each ask (to pass time)."""

    quotes: dict[str, Quote] = field(default_factory=dict)
    status: MarketStatus | None = None  # None: the status call fails
    failing: set[str] = field(default_factory=set)
    limit_after: int | None = None
    on_quote: Callable[[str], Any] | None = None
    asked: list[str] = field(default_factory=list)
    status_asked: int = 0

    async def quote(self, symbol: str) -> Quote | None:
        self.asked.append(symbol)
        if self.limit_after is not None and len(self.asked) > self.limit_after:
            raise QuoteRateLimited("HTTP 429")
        if self.on_quote is not None:
            result = self.on_quote(symbol)
            if hasattr(result, "__await__"):
                await result
        if symbol in self.failing:
            raise QuoteSourceError("HTTP 503")
        return self.quotes.get(symbol)

    async def market_status(self) -> MarketStatus:
        self.status_asked += 1
        if self.status is None:
            raise QuoteSourceError("HTTP 503")
        return self.status


def quote(symbol: str, price: str, prev_close: str, at: datetime) -> Quote:
    return Quote(
        symbol, Decimal(price), Decimal(prev_close), Decimal(price), Decimal(price),
        Decimal(price), at,
    )  # fmt: skip


def bar(symbol: str, day: date, close: str) -> Bar:
    price = Decimal(close)
    return Bar(symbol, day, price, price, price, price, price, 1_000)


@dataclass
class FakeRates:
    """Published rates per (base, quote): {effective day: value}. Answers like the
    real provider: the latest rate on or before the day asked for."""

    published: dict[tuple[str, str], dict[date, str]] = field(default_factory=dict)
    asked: list[tuple[str, str, date]] = field(default_factory=list)

    async def rate(self, base: str, quote: str, on: date) -> Rate | None:
        self.asked.append((base, quote, on))
        days = [d for d in self.published.get((base, quote), {}) if d <= on]
        if not days:
            return None
        day = max(days)
        return Rate(base, quote, Decimal(self.published[(base, quote)][day]), day)


@dataclass
class FakeBucket:
    """An in-memory private bucket. Download links name the key and expiry, unsigned."""

    objects: dict[str, tuple[bytes, str]] = field(default_factory=dict)
    fail_deletes: bool = False

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    async def get(self, key: str) -> bytes:
        return self.objects[key][0]

    async def delete(self, key: str) -> None:
        if self.fail_deletes:
            raise OSError("bucket unavailable")
        self.objects.pop(key, None)

    def download_url(self, key: str, *, filename: str, expires: timedelta) -> str:
        return f"https://bucket.test/{key}?expires={int(expires.total_seconds())}&name={filename}"


@dataclass
class FakeMailbox:
    """A mailbox holding ``emails``; ``grant`` is what signing in returns."""

    emails: dict[str, FetchedEmail] = field(default_factory=dict)
    grant: MailboxGrant = field(
        default_factory=lambda: MailboxGrant("ann@gmail.com", "refresh-token-1")
    )
    revoked: bool = False
    fetched: list[str] = field(default_factory=list)
    revocations: list[str] = field(default_factory=list)

    def authorize_url(self, *, state: str, redirect_uri: str) -> str:
        return f"https://accounts.test/auth?state={state}&redirect_uri={redirect_uri}"

    async def exchange(self, code: str, *, redirect_uri: str) -> MailboxGrant:
        if code == "no-permission":
            raise InvalidInput("Nexus needs permission to read your email to find receipts")
        return self.grant

    async def access_token(self, refresh_token: str) -> str:
        if self.revoked:
            raise MailboxRevoked("revoked")
        assert refresh_token == self.grant.refresh_token
        return "access"

    async def search(self, access_token: str, query: str, *, after: datetime) -> list[str]:
        return [i for i, e in self.emails.items() if e.received_at > after]

    async def fetch(self, access_token: str, message_id: str) -> FetchedEmail:
        self.fetched.append(message_id)
        return self.emails[message_id]

    async def revoke(self, refresh_token: str) -> None:
        self.revocations.append(refresh_token)


@dataclass
class FakeForwarding:
    """Forwarding addresses: one inbox per owner, holding ``emails`` once made."""

    emails: dict[str, FetchedEmail] = field(default_factory=dict)
    inboxes: dict[str, str] = field(default_factory=dict)  # owner -> inbox id
    deleted: list[str] = field(default_factory=list)

    async def create_inbox(self, owner: str) -> tuple[str, str]:
        inbox = self.inboxes.setdefault(owner, f"inbox-{len(self.inboxes) + 1}")
        return inbox, f"nexus-{inbox}@agentmail.test"

    async def access_token(self, refresh_token: str) -> str:
        if refresh_token in self.deleted:
            raise MailboxRevoked("deleted")
        return refresh_token

    async def search(self, access_token: str, query: str, *, after: datetime) -> list[str]:
        return [i for i, e in self.emails.items() if e.received_at > after]

    async def fetch(self, access_token: str, message_id: str) -> FetchedEmail:
        return self.emails[message_id]

    async def revoke(self, refresh_token: str) -> None:
        self.deleted.append(refresh_token)


class FakeEmailReader:
    """Receipts are emails whose subject contains 'receipt', and money received is
    one whose subject says 'received'; the amount and the other party come from
    lines like 'Total: 18.50' and 'Merchant: Grab' (or 'From: Ann') in the text."""

    async def triage(self, email: FetchedEmail) -> Screening:
        booking = "booking" in email.subject.lower()
        if "received" in email.subject.lower():
            return Screening(True, "money received", received=True)
        if "receipt" in email.subject.lower():
            return Screening(True, "receipt", booking=booking)
        return Screening(False, "travel booking" if booking else "promotion", booking=booking)

    async def read_booking(self, email: FetchedEmail) -> BookingDraft | None:
        """A JSON object on a line starting 'Booking: ', as the reader would give it."""
        for line in email.text.splitlines():
            if line.startswith("Booking: "):
                return BookingDraft.from_dict(json.loads(line.removeprefix("Booking: ")))
        return None

    async def extract(
        self, email: FetchedEmail, *, categories: Sequence[str] = (), received: bool = False
    ) -> ExpenseDraft:
        fields = dict(line.split(": ", 1) for line in email.text.splitlines() if ": " in line)
        category = fields.get("Category")
        return ExpenseDraft(
            fields.get("Total"),
            fields.get("Currency"),
            fields.get("From") if received else fields.get("Merchant"),
            fields.get("Date"),
            None if received else category if category in categories else None,
            received,
        )


def fake_email(
    message_id: str,
    subject: str,
    text: str = "",
    *,
    at: datetime = NOW,
    sender: str = "no-reply@grab.com",
    pdf: bytes | None = None,
) -> FetchedEmail:
    return FetchedEmail(message_id, at, sender, subject, text, pdf)


@dataclass
class FakeHoldings:
    """Reads every image as the same portfolio screenshot (made-up positions)."""

    holdings: ScreenshotHoldings | None = None
    reads: int = 0

    async def read(self, image: bytes, mime_type: str) -> ScreenshotHoldings:
        self.reads += 1
        if self.holdings is not None:
            return self.holdings
        return ScreenshotHoldings(
            is_portfolio=True,
            positions=[
                ScreenshotPosition(symbol="NVDA", quantity="10", average_cost="$118.40"),
                ScreenshotPosition(symbol="aapl", quantity="5", average_cost="190", currency="USD"),
                ScreenshotPosition(symbol="Total", quantity=None, average_cost=None),
            ],
        )


@dataclass
class FakeStatementPages:
    """Reads scanned pages as the given lines, page by page in the order asked; keeps
    the pictures it was shown."""

    pages: list[list[str]] = field(default_factory=list)
    shown: list[bytes] = field(default_factory=list)

    async def transcribe(self, image: bytes) -> list[str]:
        self.shown.append(image)
        return self.pages[len(self.shown) - 1] if len(self.shown) <= len(self.pages) else []


@dataclass
class FakeTripReader:
    """Reads every image as the same screenshot: by default a made-up hotel booked on
    an app, a dinner plan and a flight, for a December trip to Tokyo."""

    shot: TripShot | None = None
    reads: int = 0
    captions: list[str | None] = field(default_factory=list)

    async def read(
        self, image: bytes, mime_type: str, caption: str | None, *, today: date
    ) -> TripShot:
        self.reads += 1
        self.captions.append(caption)
        if self.shot is not None:
            return self.shot
        return TripShot(
            is_travel=True,
            entries=[
                ShotEntry(kind="hotel", hotel="Hotel Kumo", address="4-5-6 Asakusa",
                          check_in="2026-12-10", check_out="2026-12-13",
                          reference="9876543210", booked_via="Agoda", cost="64,500",
                          currency="JPY"),
                ShotEntry(kind="activity", name="Dinner at Sushi Ten", day="2026-12-12",
                          time="19:00", reference="R-55821"),
                ShotEntry(kind="flight", provider="Acme Air", reference="ZK4P7Q",
                          legs=[ShotLeg(number="ZZ12", origin="SIN", destination="NRT",
                                        departs="2026-12-10T08:25")]),
                ShotEntry(kind="activity", name="Senso-ji Temple", category="Sight"),  # no day
                ShotEntry(kind="flight", provider="Acme Air"),  # dropped: a flight needs a date
            ],
        )  # fmt: skip


def fake_place(
    pid: str,
    name: str,
    *,
    rating: str = "4.5",
    closed_on: int | None = None,  # Google's day: 0 Sunday … 6 Saturday
    reviews: tuple[str, ...] = (),
    address: str = "1 Example Street",
    location: Point | None = None,
    area: str | None = None,
    city: str | None = None,
) -> Place:
    """A made-up Google Maps place, open 11:00 to 22:00 except ``closed_on``."""
    periods = tuple(Period(d, time(11), d, time(22)) for d in range(7) if d != closed_on)
    return Place(
        id=pid,
        name=name,
        address=address,
        kind="Restaurant",
        rating=Decimal(rating),
        ratings=1200,
        price_level=2,
        maps_url=f"https://maps.example/{pid}",
        periods=periods,
        hours=tuple(f"Day {d}: 11:00 to 22:00" for d in range(7) if d != closed_on),
        reviews=tuple(
            Review(5, r, "A. Reviewer", "https://maps.example/u", "a week ago") for r in reviews
        ),
        photo=PlacePhoto(f"places/{pid}/photos/ref1", "A. Photographer", "https://maps.example/p"),
        location=location,
        area=area,
        city=city,
    )


@dataclass
class FakePlaces:
    """Made-up Google Maps: every search returns ``results``; details come from the
    same places, unless ``answers`` has one for the exact query. Counts what reached it."""

    results: list[Place] = field(default_factory=list)
    failing: bool = False
    answers: dict[str, list[Place]] = field(default_factory=dict)  # by exact query
    searches: list[str] = field(default_factory=list)
    near: list[Circle | None] = field(default_factory=list)
    looked_up: list[str] = field(default_factory=list)
    photos: list[str] = field(default_factory=list)

    async def search(self, query: str, *, limit: int, near: Circle | None = None) -> list[Place]:
        self.searches.append(query)
        self.near.append(near)
        if self.failing:
            raise PlacesError("HTTP 500")
        return self.answers.get(query, self.results)[:limit]

    async def details(self, place_id: str) -> Place | None:
        self.looked_up.append(place_id)
        if self.failing:
            raise PlacesError("HTTP 500")
        return next((p for p in self.results if p.id == place_id), None)

    async def photo(self, name: str) -> tuple[bytes, str]:
        self.photos.append(name)
        if self.failing:
            raise PlacesError("HTTP 500")
        return b"\xff\xd8 made-up place photo", "image/jpeg"


@dataclass
class FakeRoutes:
    """Made-up travel times: walking 20 min, public transport 25, driving 15, unless
    ``times`` says otherwise (None: no route that way). Counts what reached it."""

    times: dict[Mode, int | None] = field(
        default_factory=lambda: {Mode.WALK: 20, Mode.TRANSIT: 25, Mode.DRIVE: 15}
    )
    failing: bool = False
    asked: list[tuple[str, str, Mode]] = field(default_factory=list)
    # What directions answers with, and what it was asked: (origin, destination, mode, times).
    options: list[Option] = field(default_factory=list)
    directed: list[tuple[str, str, Mode, datetime | None, datetime | None]] = field(
        default_factory=list
    )

    async def route(self, origin: str, destination: str, mode: Mode) -> Leg | None:
        self.asked.append((origin, destination, mode))
        if self.failing:
            raise RoutesError("HTTP 500")
        minutes = self.times.get(mode)
        return Leg(minutes * 60, minutes * 80) if minutes is not None else None

    async def directions(
        self,
        origin: str,
        destination: str,
        mode: Mode,
        leave_at: datetime | None = None,
        arrive_by: datetime | None = None,
    ) -> list[Option]:
        self.directed.append((origin, destination, mode, leave_at, arrive_by))
        if self.failing:
            raise RoutesError("HTTP 500")
        return list(self.options)


@dataclass
class FakeImageLooker:
    """The first look at each image, made up: ``looks`` in turn (None: it fails)."""

    looks: list[ImageLook | None]
    seen: list[str | None] = field(default_factory=list)

    async def look(self, image: bytes, mime_type: str, caption: str | None) -> ImageLook:
        self.seen.append(caption)
        found = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
        if found is None:
            raise LookFailed("no look")
        return found


@dataclass
class FakeWeather:
    """Made-up weather: one place for every name, mild days with some rain."""

    asked: list[str] = field(default_factory=list)
    failing: bool = False
    # The time zone of a place by the name it is asked for ("Madrid": "Europe/Madrid").
    zones: dict[str, str] = field(default_factory=dict)
    finding_fails: bool = False  # the geocoder is down

    async def find(self, name: str) -> Spot | None:
        self.asked.append(f"find:{name}")
        if self.finding_fails:
            raise WeatherError("geocoder down")
        if name == "Nowhere":
            return None
        return Spot(name, "Exampleland", 35.0, 139.0, "JP", self.zones.get(name))

    async def forecast(self, spot: Spot, start: date, end: date) -> list[DayWeather]:
        self.asked.append(f"forecast:{start}:{end}")
        if self.failing:
            raise WeatherError("busy")
        days = (end - start).days + 1
        return [
            DayWeather(
                start + timedelta(days=i), 18.0 + i, 9.0, 60 if i == 1 else 10, 61 if i == 1 else 1
            )
            for i in range(days)
        ]

    async def past(self, spot: Spot, start: date, end: date) -> list[DayWeather]:
        self.asked.append(f"past:{start}:{end}")
        if self.failing:
            raise WeatherError("busy")
        days = (end - start).days + 1
        return [
            DayWeather(start + timedelta(days=i), 12.0 + start.year % 3, 3.0, 4 if i == 0 else 0, 3)
            for i in range(days)
        ]


@dataclass
class FakeSpeech:
    """Speech to text that "hears" the next scripted transcript (or fails, if it is an
    exception), and records the audio and format it was given."""

    script: list[str | Exception] = field(default_factory=list)
    heard: list[tuple[bytes, str]] = field(default_factory=list)
    names: list[list[str]] = field(default_factory=list)  # the names offered with each note

    async def transcribe(
        self, audio: bytes, audio_format: str, names: Sequence[str] = ()
    ) -> Transcript:
        self.heard.append((audio, audio_format))
        self.names.append(list(names))
        if not self.script:
            raise AssertionError("the speech model was called more times than scripted")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return Transcript(step, "fake/stt", 2.5, 0.0001)


def speech_down() -> SpeechError:
    return SpeechError("fake/stt: HTTP 503")


def undo_data(reply: Any) -> str:
    """The data of a reply's Undo button, which must be its only one (a reply, or its JSON)."""
    rows = reply["buttons"] if isinstance(reply, dict) else reply.buttons
    data = [b["data"] if isinstance(b, dict) else b.data for row in rows for b in row]
    assert len(data) == 1 and data[0].startswith("act:undo:"), data
    return str(data[0])
