"""Optional capabilities for view catalog entries (ADR 0007, decision 1).

Kept separate from ``views.py`` to stay well under the 800-line module limit. Every field on
``Capabilities`` is optional and defaults to ADR 0005 behaviour: card-only, read-only, no
anchors, no checks, no Stage payload or template.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

if TYPE_CHECKING:
    from nexus.agent.views import ViewKind, ViewSpec


class Surface(StrEnum):
    """Where a catalog view can render (ADR 0007)."""

    CARD = "card"
    STAGE = "stage"


@dataclass(frozen=True, slots=True)
class AnchorSpec:
    """One addressable part of a view on screen: spoken ref and server-side entity id."""

    ref: str
    entity_type: str
    entity_id: str
    label: str


@dataclass(frozen=True, slots=True)
class Capabilities:
    """Optional ADR 0007 capabilities for a ``ViewSpec``. Defaults mean 'as ADR 0005'."""

    surfaces: frozenset[Surface] = frozenset({Surface.CARD})
    anchors: Callable[[Any], Sequence[AnchorSpec]] | None = None
    editable: tuple[str, ...] = ()
    checks: tuple[Callable[[Any], Sequence[Any]], ...] = ()
    payload: type[BaseModel] | None = None
    template: str | None = None


def on_surface(spec: ViewSpec, surface: Surface) -> bool:
    """Whether ``spec`` is declared for ``surface``."""
    return surface in spec.capabilities.surfaces


def card_views() -> dict[ViewKind, ViewSpec]:
    """Every catalog view that can render as a chat card (ADR 0005)."""
    from nexus.agent.views import CATALOG

    return {kind: spec for kind, spec in CATALOG.items() if on_surface(spec, Surface.CARD)}


def stage_views() -> dict[ViewKind, ViewSpec]:
    """Every catalog view that can render on the Stage (ADR 0007)."""
    from nexus.agent.views import CATALOG

    return {kind: spec for kind, spec in CATALOG.items() if on_surface(spec, Surface.STAGE)}
