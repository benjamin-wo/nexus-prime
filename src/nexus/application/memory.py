"""What Nexus remembers: listing, searching, forgetting, correcting, recalling for a turn,
and applying the changes the memory writer proposes."""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from difflib import SequenceMatcher
from enum import StrEnum
from uuid import UUID, uuid4

from nexus.application.ports import UnitOfWork
from nexus.domain.errors import Conflict, InvalidInput, NotFound
from nexus.domain.ledger import User, UserId
from nexus.domain.memory import MAX_MEMORIES, Memory, MemoryKind, Subject, clean_memory

type UowFactory = Callable[[], UnitOfWork]

LASTING = (MemoryKind.FACT, MemoryKind.PREFERENCE)
RECALL_LASTING = 40  # facts and preferences given to the model each turn, newest first
RECALL_MATCHING = 5  # episodes that match the message
RECALL_RECENT = 3  # and the latest episodes, whatever the message
RECALL_CHARS = 2500
FIND_LIMIT = 15  # memories returned for a chat search
CLOSEST_LIMIT = 3  # near matches shown when nothing matched directly

_UUID_RE = re.compile(
    r"\[?\s*(?:id\s+)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\s*\]?",
    re.IGNORECASE,
)
_BRACKET_ID = re.compile(
    r"\[id\s+([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\]",
    re.IGNORECASE,
)
_POSSESSIVE = re.compile(r"['\u2019]s\b")
_WORD = re.compile(r"[^\W_]+")
_STOP = frozenset(
    {
        "a", "about", "an", "and", "are", "as", "at", "be", "by", "do", "for", "from",
        "he", "her", "his", "i", "in", "is", "it", "its", "me", "my", "of", "on", "or",
        "our", "she", "that", "the", "their", "them", "they", "this", "to", "us", "was",
        "we", "were", "what", "who", "with", "you", "your",
    }
)  # fmt: skip
_FORGET_ALL_TARGETS = frozenset(
    {
        "all",
        "all memories",
        "all my memories",
        "all of it",
        "all of my memories",
        "all of them",
        "everything",
        "everything about me",
        "everything you know",
        "everything you know about me",
        "everything you remember",
        "everything you remember about me",
        "my memories",
    }
)


@dataclass(frozen=True, slots=True)
class SearchResult:
    """Memories matching a query, or the closest few when nothing matched directly."""

    matches: list[Memory]
    closest: list[Memory]
    total: int


@dataclass(frozen=True, slots=True)
class Resolution:
    """Result of resolving one memory by id or words."""

    memory: Memory | None = None
    candidates: list[Memory] = field(default_factory=list)


class Action(StrEnum):
    ADD = "add"
    UPDATE = "update"
    DELETE = "delete"


@dataclass(frozen=True, slots=True)
class MemoryChange:
    action: Action
    kind: MemoryKind | None = None  # for ADD
    text: str | None = None  # for ADD and UPDATE
    happened_on: date | None = None  # for an episode
    target: UUID | None = None  # for UPDATE and DELETE
    subjects: tuple[Subject, ...] | None = None


async def list_memories(uow: UnitOfWork, actor: UserId) -> list[Memory]:
    async with uow:
        return await uow.memory.list_memories(actor)


async def forget_all(uow: UnitOfWork, actor: UserId) -> int:
    async with uow:
        removed = await uow.memory.prune_memories(actor, keep=0)
        await uow.commit()
        return removed


async def recall(uow_factory: UowFactory, user: User, message: str) -> list[Memory]:
    """The memories worth showing the model for this message."""
    async with uow_factory() as db:
        lasting = await db.memory.list_memories(user.id, LASTING, RECALL_LASTING)
        matching = await db.memory.search_memories(
            user.id, message, (MemoryKind.EPISODE,), RECALL_MATCHING
        )
        recent = await db.memory.list_memories(user.id, (MemoryKind.EPISODE,), RECALL_RECENT)
    chosen: list[Memory] = []
    for memory in [*lasting, *matching, *recent]:
        if memory.id not in {m.id for m in chosen}:
            chosen.append(memory)
    return chosen


def describe(memories: list[Memory]) -> str:
    """One line each, capped; episodes carry their date."""
    lines: list[str] = []
    size = 0
    for m in memories:
        when = f"{m.happened_on.isoformat()}: " if m.happened_on else ""
        line = f"- ({m.kind.value}) {when}{m.text}"
        if size + len(line) > RECALL_CHARS:
            break
        lines.append(line)
        size += len(line) + 1
    return "\n".join(lines)


async def apply_changes(
    uow: UnitOfWork, user: User, changes: list[MemoryChange], *, now: datetime
) -> int:
    """Apply what the writer proposed; anything malformed or not the user's is skipped.
    Returns how many changes took effect."""
    done = 0
    async with uow:
        for change in changes:
            try:
                done += await _apply(uow, user, change, now)
            except InvalidInput:
                continue
        await uow.memory.prune_memories(user.id, keep=MAX_MEMORIES)
        await uow.commit()
    return done


async def _apply(uow: UnitOfWork, user: User, change: MemoryChange, now: datetime) -> int:
    match change.action:
        case Action.ADD:
            if change.kind is None or change.text is None:
                return 0
            episode = change.kind is MemoryKind.EPISODE
            await uow.memory.insert_memory(
                Memory(
                    id=uuid4(),
                    user_id=user.id,
                    kind=change.kind,
                    text=clean_memory(change.text),
                    happened_on=change.happened_on if episode else None,
                    created_at=now,
                    updated_at=now,
                    subjects=change.subjects,
                )
            )
            return 1
        case Action.UPDATE:
            if change.target is None or change.text is None:
                return 0
            return int(
                await uow.memory.update_memory(
                    user.id,
                    change.target,
                    clean_memory(change.text),
                    now,
                    subjects=change.subjects,
                )
            )
        case Action.DELETE:
            if change.target is None:
                return 0
            return int(await uow.memory.delete_memory(user.id, change.target))


def _fold(text: str) -> str:
    """Case-folded, accents stripped, English possessives dropped."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _POSSESSIVE.sub("", plain)


def _tokens(text: str) -> list[str]:
    return _WORD.findall(_fold(text))


def _query_tokens(query: str) -> list[str]:
    raw = _tokens(query)
    filtered = [t for t in raw if t not in _STOP and len(t) >= 2]
    chosen = filtered or [t for t in raw if len(t) >= 2] or raw
    return list(dict.fromkeys(chosen))


def parse_memory_ref(value: str) -> UUID | None:
    """Extract a memory UUID from a bare id, '[id ...]' or a line containing '[id ...]'."""
    stripped = value.strip()
    match = _UUID_RE.fullmatch(stripped) or _BRACKET_ID.search(stripped)
    if match is None:
        return None
    try:
        return UUID(match.group(1))
    except ValueError:
        return None


def is_forget_all(value: str) -> bool:
    """Whether ``value`` asks to forget every memory rather than naming one."""
    normalised = " ".join(_WORD.findall(_fold(value)))
    return normalised in _FORGET_ALL_TARGETS


def _score(memory: Memory, q_folded: str, q_tokens: list[str]) -> tuple[int, int, float]:
    """Return ``(direct_score, matched_tokens, fuzzy_score)`` for one memory."""
    m_folded = _fold(memory.text)
    m_tokens = _tokens(memory.text)
    m_token_set = set(m_tokens)
    direct = 0
    matched = 0
    if m_folded == q_folded:
        direct += 1000
    if len(q_folded) >= 2 and q_folded in m_folded:
        direct += 200
    for qt in q_tokens:
        if qt in m_token_set:
            direct += 30
            matched += 1
        elif any(mt.startswith(qt) for mt in m_tokens) or any(
            qt.startswith(mt) for mt in m_tokens if len(mt) >= 3
        ):
            direct += 20
            matched += 1
        elif len(qt) >= 3 and qt in m_folded:
            direct += 10
            matched += 1
    if len(q_tokens) >= 2 and matched == len(q_tokens):
        direct += 50
    if direct > 0:
        return direct, matched, 0.0
    fuzzy = 0.0
    for qt in q_tokens:
        if len(qt) < 3:
            continue
        for mt in m_tokens:
            if len(mt) < 3:
                continue
            ratio = SequenceMatcher(None, qt, mt).ratio()
            if ratio > fuzzy:
                fuzzy = ratio
    return 0, 0, fuzzy


async def find_memories(
    uow: UnitOfWork,
    actor: UserId,
    query: str,
    *,
    kind: MemoryKind | None = None,
    limit: int = FIND_LIMIT,
) -> SearchResult:
    """Search all of ``actor``'s memories in code (at most MAX_MEMORIES rows).

    Finds plain words, names (including possessives like "Ann's job" -> "Ann works at DBS")
    and partial words. When nothing matches directly, returns up to ``CLOSEST_LIMIT`` close
    matches if any exist, never claiming they matched.
    """
    kinds = (kind,) if kind is not None else None
    async with uow:
        all_memories = await uow.memory.list_memories(actor, kinds, limit=MAX_MEMORIES)
    if not all_memories:
        return SearchResult([], [], 0)
    q_folded = _fold(query).strip()
    if not q_folded:
        return SearchResult(all_memories[:limit], [], len(all_memories))
    q_tokens = _query_tokens(query)
    if not q_tokens:
        return SearchResult([], [], 0)
    direct: list[tuple[int, Memory]] = []
    near: list[tuple[float, Memory]] = []
    for m in all_memories:
        score, _, fuzzy = _score(m, q_folded, q_tokens)
        if score > 0:
            direct.append((score, m))
        elif fuzzy >= 0.65:
            near.append((fuzzy, m))
    if direct:
        direct.sort(key=lambda pair: pair[0], reverse=True)
        return SearchResult([m for _, m in direct[:limit]], [], len(direct))
    near.sort(key=lambda pair: pair[0], reverse=True)
    return SearchResult([], [m for _, m in near[:CLOSEST_LIMIT]], 0)


async def resolve_memory(uow: UnitOfWork, actor: UserId, ref_or_words: str) -> Resolution:
    """Resolve ``ref_or_words`` to one of ``actor``'s memories, or return candidates.

    A UUID reference matches only that exact memory of ``actor`` (never another user's).
    Words match unambiguously only when one memory matches, or when one memory is an exact
    match (or matches every query word) and no other does.
    """
    async with uow:
        all_memories = await uow.memory.list_memories(actor, limit=MAX_MEMORIES)
    if not all_memories:
        return Resolution()
    parsed = parse_memory_ref(ref_or_words)
    if parsed is not None:
        found = next((m for m in all_memories if m.id == parsed), None)
        return Resolution(memory=found)
    q_folded = _fold(ref_or_words).strip()
    q_tokens = _query_tokens(ref_or_words)
    if not q_folded or not q_tokens:
        return Resolution()
    scored: list[tuple[int, int, Memory]] = []
    for m in all_memories:
        score, matched, _ = _score(m, q_folded, q_tokens)
        if score > 0:
            scored.append((score, matched, m))
    if not scored:
        return Resolution()
    scored.sort(key=lambda item: item[0], reverse=True)
    if len(scored) == 1:
        return Resolution(memory=scored[0][2])
    _, top_matched, top_mem = scored[0]
    _, second_matched, second_mem = scored[1]
    if _fold(top_mem.text) == q_folded and _fold(second_mem.text) != q_folded:
        return Resolution(memory=top_mem)
    if len(q_tokens) >= 2 and top_matched == len(q_tokens) and second_matched < len(q_tokens):
        return Resolution(memory=top_mem)
    return Resolution(candidates=[m for _, _, m in scored[:FIND_LIMIT]])


async def forget_if_unchanged(
    uow: UnitOfWork, actor: UserId, memory_id: UUID, *, expected_text: str
) -> Memory:
    """Forget one of ``actor``'s memories only if it still exists with ``expected_text``."""
    async with uow:
        current = next(
            (
                m
                for m in await uow.memory.list_memories(actor, limit=MAX_MEMORIES)
                if m.id == memory_id
            ),
            None,
        )
        if current is None:
            raise NotFound("that memory is already gone")
        if current.text != expected_text:
            raise Conflict("that memory changed since you confirmed")
        if not await uow.memory.delete_memory(actor, memory_id, if_text=expected_text):
            raise Conflict("that memory changed since you confirmed")
        await uow.commit()
        return current


async def correct_if_unchanged(
    uow: UnitOfWork,
    actor: UserId,
    memory_id: UUID,
    new_text: str,
    *,
    expected_text: str,
    now: datetime,
) -> Memory:
    """Update one of ``actor``'s memories only if it still exists with ``expected_text``."""
    cleaned = clean_memory(new_text)
    async with uow:
        current = next(
            (
                m
                for m in await uow.memory.list_memories(actor, limit=MAX_MEMORIES)
                if m.id == memory_id
            ),
            None,
        )
        if current is None:
            raise NotFound("that memory is already gone")
        if current.text != expected_text:
            raise Conflict("that memory changed since you confirmed")
        if not await uow.memory.update_memory(
            actor, memory_id, cleaned, now, subjects=None, if_text=expected_text
        ):
            raise Conflict("that memory changed since you confirmed")
        await uow.commit()
        return replace(current, text=cleaned, updated_at=now, subjects=None)
