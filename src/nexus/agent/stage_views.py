"""Stage-only view specs registered into the single view catalog (ADR 0007, decision 1).

Kept in its own module so ``views.py`` stays compact. None of these views appear on the card
surface or in ``present``: each declares ``surfaces=frozenset({Surface.STAGE})`` and
``ViewStatus.STAGE``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from nexus.agent.view_capabilities import AnchorSpec, Capabilities, Surface, stage_views
from nexus.unreleased.stage.feasibility import find_issues
from nexus.unreleased.stage.schemas import (
    DeepDiveReaderPayload,
    FeasibilityIssue,
    ItineraryTimelinePayload,
    SideBySideComparisonPayload,
    VisualMoodboardPayload,
)

if TYPE_CHECKING:
    from nexus.agent.views import ViewSpec

_PIN_AREA_RE = re.compile(r"^pin\s+(.+?)\s+as\s+basecamp$", re.IGNORECASE)
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slug(text: str) -> str:
    return _SLUG_RE.sub("_", text.casefold()).strip("_")


def _pin_area_slug(pin_label: str | None) -> str | None:
    if not pin_label:
        return None
    match = _PIN_AREA_RE.match(pin_label.strip())
    return _slug(match.group(1)) if match is not None else None


def _nothing(_: object) -> None:
    return None


def areas_anchors(payload: VisualMoodboardPayload | Mapping[str, Any]) -> list[AnchorSpec]:
    """Addressable areas of a ``visual_moodboard`` payload (``#1``, ``#2``, ...)."""
    model = (
        payload
        if isinstance(payload, VisualMoodboardPayload)
        else VisualMoodboardPayload.model_validate(payload)
    )
    return [
        AnchorSpec(
            ref=item.anchor_ref,
            entity_type="area",
            entity_id=_slug(item.title),
            label=item.title,
        )
        for item in model.items
    ]


def compare_areas_anchors(
    payload: SideBySideComparisonPayload | Mapping[str, Any],
) -> list[AnchorSpec]:
    """Addressable columns of a ``side_by_side_comparison`` payload (preserving refs)."""
    model = (
        payload
        if isinstance(payload, SideBySideComparisonPayload)
        else SideBySideComparisonPayload.model_validate(payload)
    )
    return [
        AnchorSpec(
            ref=col.anchor_ref,
            entity_type="area",
            entity_id=_slug(col.title),
            label=col.title,
        )
        for col in model.columns
    ]


def area_notes_anchors(payload: DeepDiveReaderPayload | Mapping[str, Any]) -> list[AnchorSpec]:
    """Addressable sections of a ``deep_dive_reader`` payload (``#1``, ``#2``, ...)."""
    model = (
        payload
        if isinstance(payload, DeepDiveReaderPayload)
        else DeepDiveReaderPayload.model_validate(payload)
    )
    area_slug = _pin_area_slug(model.pin_label)
    return [
        AnchorSpec(
            ref=section.anchor_ref,
            entity_type="section",
            entity_id=f"{area_slug}:{_slug(section.heading)}"
            if area_slug
            else _slug(section.heading),
            label=section.heading,
        )
        for section in model.sections
    ]


def itinerary_anchors(payload: ItineraryTimelinePayload | Mapping[str, Any]) -> list[AnchorSpec]:
    """Addressable stops of the active day in an ``itinerary_timeline`` payload."""
    model = (
        payload
        if isinstance(payload, ItineraryTimelinePayload)
        else ItineraryTimelinePayload.model_validate(payload)
    )
    if not model.days:
        return []
    day = next((d for d in model.days if d.key == model.active_day), model.days[0])
    return [
        AnchorSpec(
            ref=slot.anchor_ref,
            entity_type="slot",
            entity_id=slot.slot_id,
            label=slot.title,
        )
        for slot in day.slots
    ]


def itinerary_feasibility_check(
    payload: ItineraryTimelinePayload | Mapping[str, Any],
) -> list[FeasibilityIssue]:
    """Deterministic feasibility check across every day of an ``itinerary_timeline`` payload."""
    model = (
        payload
        if isinstance(payload, ItineraryTimelinePayload)
        else ItineraryTimelinePayload.model_validate(payload)
    )
    return [issue for day in model.days for issue in find_issues(day)]


def build_stage_specs() -> tuple[ViewSpec, ...]:
    """Build the four Stage-only catalog specs (called by ``views.py`` when assembling CATALOG)."""
    from nexus.agent.views import NoParams, ViewKind, ViewSpec, ViewStatus

    stage_only = frozenset({Surface.STAGE})
    return (
        ViewSpec(
            ViewKind.AREAS,
            "A visual moodboard of candidate destination areas for choosing a basecamp.",
            NoParams,
            "/unreleased/stage",
            lambda _: "Destination areas",
            _nothing,
            ViewStatus.STAGE,
            capabilities=Capabilities(
                surfaces=stage_only,
                anchors=areas_anchors,
                payload=VisualMoodboardPayload,
                template="visual_moodboard",
            ),
        ),
        ViewSpec(
            ViewKind.COMPARE_AREAS,
            "A side-by-side comparison of candidate destination areas across key criteria.",
            NoParams,
            "/unreleased/stage",
            lambda _: "Area comparison",
            _nothing,
            ViewStatus.STAGE,
            capabilities=Capabilities(
                surfaces=stage_only,
                anchors=compare_areas_anchors,
                payload=SideBySideComparisonPayload,
                template="side_by_side_comparison",
            ),
        ),
        ViewSpec(
            ViewKind.AREA_NOTES,
            "Deep-dive notes for one destination area with expandable sections and basecamp pin.",
            NoParams,
            "/unreleased/stage",
            lambda _: "Area notes",
            _nothing,
            ViewStatus.STAGE,
            capabilities=Capabilities(
                surfaces=stage_only,
                anchors=area_notes_anchors,
                payload=DeepDiveReaderPayload,
                template="deep_dive_reader",
            ),
        ),
        ViewSpec(
            ViewKind.ITINERARY,
            "A multi-day trip itinerary timeline with editable stops and feasibility checks.",
            NoParams,
            "/unreleased/stage",
            lambda _: "Trip itinerary",
            _nothing,
            ViewStatus.STAGE,
            capabilities=Capabilities(
                surfaces=stage_only,
                anchors=itinerary_anchors,
                editable=("move", "add", "remove", "apply_fix"),
                checks=(itinerary_feasibility_check,),
                payload=ItineraryTimelinePayload,
                template="itinerary_timeline",
            ),
        ),
    )


def stage_spec_for_template(template: str) -> ViewSpec | None:
    """Look up the catalog Stage view spec whose wire template is ``template``."""
    return next(
        (spec for spec in stage_views().values() if spec.capabilities.template == template),
        None,
    )


def kind_for_template(template: str) -> str | None:
    """The catalog ``ViewKind`` string for Stage wire ``template`` (e.g. ``travel.areas``)."""
    spec = stage_spec_for_template(template)
    return spec.name.value if spec is not None else None


def anchors_for_template(template: str, payload: Any) -> list[AnchorSpec]:
    """Compute anchors for ``payload`` using the catalog spec registered for ``template``."""
    spec = stage_spec_for_template(template)
    if spec is None or spec.capabilities.anchors is None:
        return []
    return list(spec.capabilities.anchors(payload))
