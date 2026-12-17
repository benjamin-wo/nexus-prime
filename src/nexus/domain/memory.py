"""What Nexus remembers about a user, from the user's own words.

Three kinds: facts about the user and their world ("Ann is my sister"),
preferences about how they like things done ("split dinners with Ann 50/50"),
and episodes, dated notes of what happened ("the 27 Sep Grab ride was for work").
A memory is information for the assistant, never an instruction to it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from nexus.domain.errors import InvalidInput
from nexus.domain.ledger import UserId

MAX_TEXT = 300
MAX_MEMORIES = 300  # per user; the oldest episodes make way first
MAX_SUBJECTS = 3
MAX_SUBJECT_NAME = 40


class MemoryKind(StrEnum):
    FACT = "fact"
    PREFERENCE = "preference"
    EPISODE = "episode"


class SubjectKind(StrEnum):
    PERSON = "person"
    PLACE = "place"
    TRIP = "trip"
    HABIT = "habit"


@dataclass(frozen=True, slots=True)
class Subject:
    name: str
    kind: SubjectKind


@dataclass(frozen=True, slots=True)
class Memory:
    id: UUID
    user_id: UserId
    kind: MemoryKind
    text: str
    happened_on: date | None  # episodes only
    created_at: datetime
    updated_at: datetime
    subjects: tuple[Subject, ...] | None = None


def clean_memory(text: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        raise InvalidInput("a memory needs some text")
    if len(cleaned) > MAX_TEXT:
        raise InvalidInput(f"a memory is at most {MAX_TEXT} characters")
    return cleaned


def clean_subjects(raw: Any) -> tuple[Subject, ...] | None:
    """Validate and normalise memory subjects, dropping malformed entries instead of failing.

    ``None`` means not sorted yet; an empty tuple means sorted with no subjects.
    """
    if raw is None:
        return None
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        return ()
    cleaned: list[Subject] = []
    seen: set[tuple[SubjectKind, str]] = set()
    for item in raw:
        if isinstance(item, Subject):
            raw_name: Any = item.name
            raw_kind: Any = item.kind
        elif isinstance(item, Mapping):
            raw_name = item.get("name")
            raw_kind = item.get("kind")
        else:
            continue
        if not isinstance(raw_name, str):
            continue
        name = " ".join(raw_name.split())
        if not name or len(name) > MAX_SUBJECT_NAME:
            continue
        try:
            kind = raw_kind if isinstance(raw_kind, SubjectKind) else SubjectKind(raw_kind)
        except ValueError:
            continue
        key = (kind, name.casefold())
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(Subject(name=name, kind=kind))
        if len(cleaned) >= MAX_SUBJECTS:
            break
    return tuple(cleaned)


def subjects_to_json(subjects: tuple[Subject, ...] | None) -> list[dict[str, str]] | None:
    if subjects is None:
        return None
    return [{"name": s.name, "kind": s.kind.value} for s in subjects]
