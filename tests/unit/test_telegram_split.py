"""A long answer reaches Telegram whole, in several messages, never cut mid-word."""

import json
import re
import unicodedata
from typing import Any

import httpx

from nexus.agent.service import Button
from nexus.channels.telegram.client import MAX_TEXT, HttpTelegramClient
from nexus.channels.telegram.split import split_text


def units(text: str) -> int:
    """Telegram counts UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def test_a_short_text_is_one_message() -> None:
    assert split_text("hello") == ["hello"]
    assert split_text("") == [""]


def test_splits_at_paragraphs_first_and_loses_nothing() -> None:
    paragraphs = [f"Paragraph {n}: " + "word " * 300 for n in range(8)]
    text = "\n\n".join(p.strip() for p in paragraphs)
    parts = split_text(text, 4096)
    assert len(parts) > 1
    assert all(units(p) <= 4096 for p in parts)
    assert all(p.startswith("Paragraph") for p in parts)  # cut between paragraphs
    assert squash(" ".join(parts)) == squash(text)


def test_falls_back_to_lines_then_sentences_then_words() -> None:
    lines = "\n".join(f"line {n} " + "x" * 100 for n in range(100))
    parts = split_text(lines, 500)
    assert all(units(p) <= 500 and p.startswith("line") for p in parts)
    assert squash(" ".join(parts)) == squash(lines)

    sentences = " ".join(f"This is sentence number {n}." for n in range(200))
    parts = split_text(sentences, 400)
    assert all(units(p) <= 400 and p.endswith(".") for p in parts)
    assert squash(" ".join(parts)) == squash(sentences)

    words = " ".join(f"w{n}" for n in range(2000))
    parts = split_text(words, 300)
    assert all(units(p) <= 300 for p in parts)
    assert " ".join(parts).split() == words.split()  # no word is cut in two


def test_a_link_is_never_cut_in_two() -> None:
    link = "https://example.com/" + "a" * 60
    text = ("filler " * 40 + link + " ") * 10
    parts = split_text(text, 300)
    assert sum(p.count(link) for p in parts) == 10


def test_one_endless_word_is_cut_hard_but_whole_characters_stay_whole() -> None:
    text = "😀" * 3000  # 2 UTF-16 units each
    parts = split_text(text, 4096)
    assert all(units(p) <= 4096 for p in parts)
    assert "".join(parts) == text
    for part in parts:
        part.encode("utf-16-le")  # raises on a lone surrogate


def test_a_joined_emoji_or_accent_is_not_split() -> None:
    family = "👨\u200d👩\u200d👧"
    text = family * 400
    parts = split_text(text, 1000)
    assert "".join(parts) == text
    assert all(p.startswith("👨") and p.endswith("👧") for p in parts)

    accented = "e\u0301" * 900
    parts = split_text(accented, 1000)
    assert "".join(parts) == accented
    assert all(not unicodedata.combining(p[0]) for p in parts)


def telegram(sent: list[dict[str, Any]]) -> HttpTelegramClient:
    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append({"method": request.url.path.rsplit("/", 1)[-1], **body})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 40 + len(sent)}})

    return HttpTelegramClient("1:t", httpx.AsyncClient(transport=httpx.MockTransport(answer)))


async def test_send_message_sends_all_of_a_long_text_with_buttons_on_the_last() -> None:
    sent: list[dict[str, Any]] = []
    text = "\n\n".join(f"Part {n}: " + "word " * 250 for n in range(6))
    last = await telegram(sent).send_message(9, text, [[Button("Undo", "act:undo:r1")]])
    assert len(sent) > 1
    assert all(len(m["text"]) <= MAX_TEXT for m in sent)
    assert ["reply_markup" in m for m in sent] == [False] * (len(sent) - 1) + [True]
    assert squash(" ".join(m["text"] for m in sent)) == squash(text)
    assert last == 40 + len(sent)  # the message the buttons are on


async def test_a_short_message_is_one_call() -> None:
    sent: list[dict[str, Any]] = []
    await telegram(sent).send_message(9, "hi", [[Button("Yes", "y")]], preview=False)
    assert len(sent) == 1 and sent[0]["link_preview_options"] == {"is_disabled": True}


async def test_editing_to_a_long_text_keeps_all_of_it() -> None:
    sent: list[dict[str, Any]] = []
    text = "\n\n".join(f"Part {n}: " + "word " * 250 for n in range(6))
    await telegram(sent).edit_text(9, 77, text, [[Button("Open", "x")]])
    assert sent[0]["method"] == "editMessageText" and sent[0]["message_id"] == 77
    assert all(m["method"] == "sendMessage" for m in sent[1:]) and len(sent) > 1
    assert all(len(m["text"]) <= MAX_TEXT for m in sent)
    assert squash(" ".join(m["text"] for m in sent)) == squash(text)
    assert "reply_markup" in sent[-1] and sent[-1]["reply_markup"]["inline_keyboard"]


async def test_a_short_edit_is_one_call_with_its_buttons() -> None:
    sent: list[dict[str, Any]] = []
    await telegram(sent).edit_text(9, 77, "short", [[Button("Open", "x")]])
    assert len(sent) == 1 and sent[0]["reply_markup"]["inline_keyboard"]
