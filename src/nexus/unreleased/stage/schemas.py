"""Wire contract for the unreleased Stage demo (RFC v1.5 §4 and §10).

One WebSocket, ``/api/unreleased/stage/ws``, carries every message. Each message is a JSON
object with a ``type``. Server messages are ``ServerMessage``; client messages are
``ClientMessage``. Binary frames from the client are microphone audio between
``voice.audio_start`` and ``voice.audio_end``.

The model never writes a user id, an entity id or a figure onto a screen: payloads are built by
code from tool results, and an anchor ref (``#1``) is resolved to its entity on the server.
``web/src/unreleased/stage/types.ts`` mirrors this file; change both together.
"""

from collections.abc import Iterator, Mapping
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


TemplateId = Literal[
    "visual_moodboard", "side_by_side_comparison", "deep_dive_reader", "itinerary_timeline"
]


class VoiceAnchor(Wire):
    ref: str  # spoken handle: "#1", "#2"
    entity_type: Literal["place", "area", "slot", "section", "day"]
    entity_id: str  # server-side id (Google place id, slot id); never trusted from the model
    label: str


# --- Template payloads -------------------------------------------------------------------


class MoodboardItem(Wire):
    anchor_ref: str
    title: str
    subtitle: str
    image_url: str | None = None
    attribution: str = ""
    place_id: str | None = None
    lat: float | None = None
    lng: float | None = None


class VisualMoodboardPayload(Wire):
    layout: Literal["2x2", "3x2"] = "2x2"
    items: list[MoodboardItem]


class ComparisonColumn(Wire):
    anchor_ref: str
    title: str
    subtitle: str
    image_url: str | None = None
    badge: str | None = None


class ComparisonMetric(Wire):
    label: str  # "Transit to Kyoto Station", "Crowds before 9 am", "Coffee within 10 min walk"
    values: list[str]  # one per column, built by code
    best_index: int | None = None  # the column this row favours, highlighted


class SideBySideComparisonPayload(Wire):
    columns: list[ComparisonColumn]
    metrics: list[ComparisonMetric]


class ReaderSection(Wire):
    anchor_ref: str
    heading: str
    summary: str
    body: str
    default_open: bool = False


class DeepDiveReaderPayload(Wire):
    subtitle: str
    image_url: str | None = None
    source_label: str  # "Wikivoyage, Google Places"
    sections: list[ReaderSection]
    pin_label: str | None = None  # "Pin Okazaki as basecamp"; None = no pin toggle
    pinned: bool = False


PlanKind = Literal["sight", "meal", "cafe", "reset", "walk", "shopping"]
# A real trip also has stays and journeys: shown on the timeline, never added by the model.
SlotKind = Literal["sight", "meal", "cafe", "reset", "walk", "shopping", "stay", "flight", "train"]


class ItinerarySlot(Wire):
    slot_id: str
    anchor_ref: str
    start: str  # "09:30", 24-hour local time
    duration_min: int = Field(ge=5, le=600)
    title: str
    kind: SlotKind
    place_id: str | None = None
    lat: float | None = None
    lng: float | None = None
    opening: str | None = None  # "08:30-17:00" local; None = unknown or always open
    transit_to_next_min: int | None = None  # filled by the feasibility check
    transit_mode: Literal["walk", "transit", "drive"] | None = None
    rain_swap: str | None = None  # indoor alternative shown as a tag
    fixed_start: bool = False  # a booking (lunch at 12:00): reflow never moves it


class ItineraryDay(Wire):
    key: str  # "day_1"
    label: str  # "Day 1 · Okazaki & Higashiyama"
    date: str | None = None  # ISO date
    slots: list[ItinerarySlot]


Conflict = Literal["transit_gap", "closed", "overlap"]


class FeasibilityIssue(Wire):
    day_key: str
    slot_id: str
    kind: Conflict
    message: str  # "38 min transit leaves 7 min before 12:00 lunch"
    suggested_start: str | None = None  # "12:45": the one-tap fix


class ItineraryTimelinePayload(Wire):
    city: str
    days: list[ItineraryDay]
    active_day: str  # a day key
    issues: list[FeasibilityIssue] = Field(default_factory=list)
    # The user's trip this screen was opened from (its id, server side); None for a draft made
    # from scratch. Saving a screen with one makes a NEW trip and never touches that one.
    source_trip: str | None = None


class _CatalogPayloads(Mapping[str, type[Wire]]):
    """Template -> payload model lookup backed by the view catalog's Stage views."""

    def _resolved(self) -> dict[str, type[Wire]]:
        from nexus.agent.view_capabilities import stage_views

        resolved: dict[str, type[Wire]] = {}
        for spec in stage_views().values():
            template = spec.capabilities.template
            payload_cls = spec.capabilities.payload
            if template is not None and payload_cls is not None and issubclass(payload_cls, Wire):
                resolved[template] = payload_cls
        return resolved

    def __getitem__(self, key: str) -> type[Wire]:
        return self._resolved()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._resolved())

    def __len__(self) -> int:
        return len(self._resolved())


PAYLOADS: Mapping[str, type[Wire]] = _CatalogPayloads()


def validate_payload(template: TemplateId, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload checked against its catalog view's model, as plain JSON."""
    return PAYLOADS[template].model_validate(payload).model_dump(mode="json")


def _kind_of(template: str) -> str | None:
    """The catalog view kind of a Stage template (ADR 0007): read from the catalog, imported
    here lazily because the catalog's Stage views import these payload models."""
    from nexus.agent.stage_views import kind_for_template

    return kind_for_template(template)


# --- Screens -----------------------------------------------------------------------------


class StageScreen(Wire):
    screen_id: str
    template: TemplateId
    kind: str | None = None  # the catalog view kind; always follows from ``template``

    @model_validator(mode="after")
    def _fill_kind(self) -> Self:
        if self.kind is None:
            self.kind = _kind_of(self.template)
        return self

    title: str
    glasses_chip: str = Field(max_length=48)
    crumb: str  # short breadcrumb label: "Moodboard", "Compare", "Day 1"
    anchors: list[VoiceAnchor]
    payload: dict[str, Any]
    pinned: bool = False
    created_at: datetime


class StageSummary(Wire):
    screen_id: str
    template: TemplateId
    kind: str | None = None  # the catalog view kind; always follows from ``template``

    @model_validator(mode="after")
    def _fill_kind(self) -> Self:
        if self.kind is None:
            self.kind = _kind_of(self.template)
        return self

    title: str
    crumb: str
    pinned: bool
    created_at: datetime


# --- Server -> client --------------------------------------------------------------------


class SyncMsg(Wire):
    type: Literal["stage.sync"] = "stage.sync"
    active: StageScreen | None
    recent: list[StageSummary]


class PushMsg(Wire):
    type: Literal["stage.push"] = "stage.push"
    screen: StageScreen


class PatchMsg(Wire):
    type: Literal["stage.patch"] = "stage.patch"
    screen: StageScreen  # the whole new screen; the client diffs and animates changed_refs
    changed_refs: list[str] = Field(default_factory=list)
    undoable: bool = True


class DismissMsg(Wire):
    type: Literal["stage.dismiss"] = "stage.dismiss"
    screen_id: str


class TargetMsg(Wire):
    """Lock-on: pulse these anchors before tools finish (< 200 ms after intent)."""

    type: Literal["stage.target"] = "stage.target"
    screen_id: str
    anchors: list[str]
    status_pill: str | None = None


NavAction = Literal["drill_in", "recall", "switch_tab", "focus_slot", "open_stack"]


class NavMsg(Wire):
    type: Literal["stage.nav"] = "stage.nav"
    screen_id: str
    action: NavAction
    target_id: str | None = None  # screen id (recall), day key (switch_tab), slot id (focus_slot)
    echo: str | None = None  # 1.5 s directional pill: "→ Day 2"


class OverlayMsg(Wire):
    """A confirm sheet for a write (save the trip draft). Nothing is written until approve."""

    type: Literal["stage.overlay"] = "stage.overlay"
    overlay_id: str
    open: bool = True
    title: str = ""
    summary: str = ""
    lines: list[str] = Field(default_factory=list)
    confirm_label: str = "Confirm"


VoiceState = Literal["idle", "listening", "transcribing", "thinking", "speaking"]


class VoiceStatusMsg(Wire):
    type: Literal["voice.status"] = "voice.status"
    state: VoiceState
    pill: str | None = None  # "Recalculating transit…"


class TranscriptMsg(Wire):
    type: Literal["voice.transcript"] = "voice.transcript"
    role: Literal["user", "agent"]
    text: str
    final: bool = True


class AudioMsg(Wire):
    """One spoken sentence: 16-bit little-endian mono PCM, base64."""

    type: Literal["voice.audio"] = "voice.audio"
    turn_id: str
    seq: int
    sample_rate: int = 24000
    pcm_b64: str
    last: bool = False


class ErrorMsg(Wire):
    type: Literal["error"] = "error"
    message: str


class PingMsg(Wire):
    type: Literal["ping"] = "ping"


ServerMessage = Annotated[
    SyncMsg
    | PushMsg
    | PatchMsg
    | DismissMsg
    | TargetMsg
    | NavMsg
    | OverlayMsg
    | VoiceStatusMsg
    | TranscriptMsg
    | AudioMsg
    | ErrorMsg
    | PingMsg,
    Field(discriminator="type"),
]


# --- Client -> server --------------------------------------------------------------------

ActionKind = Literal[
    "select_anchor",
    "pin",
    "unpin",
    "dismiss",
    "reorder_slot",
    "apply_fix",
    "undo",
    "recall",
    "switch_tab",
    "confirm",
    "cancel",
]


class ActionMsg(Wire):
    type: Literal["stage.action"] = "stage.action"
    screen_id: str
    action: ActionKind
    anchor: str | None = None
    # reorder_slot: {"day_key", "slot_id", "new_index"}; apply_fix: {"day_key", "slot_id"};
    # recall: {"target_screen_id"}; switch_tab: {"day_key"}; confirm/cancel: {"overlay_id"}
    payload: dict[str, Any] = Field(default_factory=dict)


class TelemetryMsg(Wire):
    type: Literal["client.telemetry"] = "client.telemetry"
    event: Literal["opened", "glanced", "dismissed"]
    screen_id: str
    dwell_ms: int | None = None


class TextTurnMsg(Wire):
    """A typed turn, handled exactly like a transcribed one (keyboard fallback, tests)."""

    type: Literal["voice.text"] = "voice.text"
    text: str = Field(min_length=1, max_length=2000)


class AudioStartMsg(Wire):
    type: Literal["voice.audio_start"] = "voice.audio_start"
    mime: str  # MediaRecorder's type, e.g. "audio/webm;codecs=opus"


class AudioEndMsg(Wire):
    type: Literal["voice.audio_end"] = "voice.audio_end"


class BargeInMsg(Wire):
    """The user started talking: stop speaking and drop the rest of this turn's audio."""

    type: Literal["voice.barge_in"] = "voice.barge_in"


class PongMsg(Wire):
    type: Literal["pong"] = "pong"


ClientMessage = Annotated[
    ActionMsg | TelemetryMsg | TextTurnMsg | AudioStartMsg | AudioEndMsg | BargeInMsg | PongMsg,
    Field(discriminator="type"),
]
