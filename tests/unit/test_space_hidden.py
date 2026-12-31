"""Numbers-free rendering of a space: figures of the body and of what is eaten go, words and
shapes stay (ADR 0009, decision 7). Made-up data."""

from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

from nexus.domain.blocks import Look
from nexus.domain.ledger import UserId
from nexus.domain.space_hidden import CHECK_IN, censor, hide_blocks, redact
from nexus.domain.spaces import (
    Item,
    MeasureData,
    NoteData,
    ResultData,
    TaskData,
    new_item,
    new_space,
    parse_item,
)

NOW = datetime(2026, 9, 28, 4, 0, tzinfo=UTC)


SPACE = new_space(user_id=UserId(uuid4()), title="Weight", look=Look.TRACK, now=NOW)


def item(raw: dict[str, Any], *before: Item) -> Item:
    return new_item(SPACE, list(before), parse_item(raw), NOW)


def test_a_figure_in_a_body_or_food_unit_is_taken_out_of_free_text() -> None:
    assert redact("Down to 74.5 kg by June") == "Down to (figure hidden) by June"
    assert redact("1,850 kcal, 62g protein") == "(figure hidden), (figure hidden) protein"
    assert redact("waist 82 cm") == "waist (figure hidden)"
    assert redact("Book the venue for 12 people") == "Book the venue for 12 people"
    assert redact("5k in 24:10") == "5k in 24:10"


def test_a_hidden_measure_loses_its_target_and_its_results_their_value() -> None:
    m = item({"kind": "measure", "label": "Weight", "unit": "number", "unit_label": "kg",
              "target": "74.5"})  # fmt: skip
    r = item({"kind": "result", "measure_id": str(m.id), "value": "83.4", "on": "2026-09-27"}, m)
    out = censor([m, r], {m.id, r.id}, redacting=True)
    assert isinstance(out[0].data, MeasureData) and out[0].data.target is None
    assert isinstance(out[1].data, ResultData) and out[1].data.value == 0


def test_free_text_loses_figures_but_other_items_stay() -> None:
    note = item({"kind": "note", "text": "Aim for 1,850 kcal"})
    task = item({"kind": "task", "title": "Weigh in at 80 kg"})
    kept = item({"kind": "task", "title": "Book the venue"})
    out = censor([note, task, kept], frozenset(), redacting=True)
    assert isinstance(out[0].data, NoteData) and "1,850" not in out[0].data.text
    assert isinstance(out[1].data, TaskData) and "80" not in out[1].data.title
    assert out[2] == kept


def block(name: str, **data: Any) -> Any:
    return {"block": name, "version": 1, "heading": "H", "itemIds": [], "fellBackFrom": None,
            "data": data}  # fmt: skip


def test_a_trend_over_a_hidden_measure_says_which_way_and_how_many_and_no_number() -> None:
    mid = uuid4()
    trend = block(
        "trend", itemId=str(mid), measure="Weight", unit="kg", direction="down",
        points=[{"itemId": "a", "date": "2026-09-01", "dateText": "1 Sep",
                 "value": {"text": "83.4 kg", "value": 83.4}}],
        target={"text": "74.5 kg", "value": 74.5}, change="down 3.8 kg", lowerIsBetter=True,
        hidden=False, checkIns=2, targetSet=True,
    )  # fmt: skip
    (out,) = hide_blocks([trend], {mid}, redacting=True)
    data: Any = out["data"]
    assert data["hidden"] and data["points"] == [] and data["target"] is None
    assert data["change"] == "down" and data["checkIns"] == 2 and data["targetSet"] is True
    assert "83.4" not in repr(out) and "74.5" not in repr(out)
    # a trend over another measure is not touched
    (same,) = hide_blocks([trend], {uuid4()}, redacting=True)
    assert same == trend


def test_a_fill_over_a_hidden_measure_is_a_bar_with_no_counts() -> None:
    mid = uuid4()
    fig = {"text": "1,200", "value": 1200.0}
    fill = block(
        "fill", itemId=str(mid), measure="Calories", done=fig, total=fig, remaining=fig,
        shape="marks", fraction=0.4, addsUp=True, hidden=False,
    )  # fmt: skip
    (out,) = hide_blocks([fill], {mid}, redacting=True)
    data: Any = out["data"]
    assert data["shape"] == "bar" and data["fraction"] == 0.4 and data["hidden"]
    assert data["done"]["text"] == "" and "1,200" not in repr(out)


def test_a_list_row_for_a_hidden_result_reads_as_a_check_in() -> None:
    rid, mid = uuid4(), uuid4()
    rows = [
        {"itemId": str(rid), "kind": "result", "title": "Weight", "detail": "27 Sep",
         "figure": {"text": "83.4 kg", "value": 83.4}, "done": None},
        {"itemId": str(mid), "kind": "measure", "title": "Weight", "detail": "Target 74.5 kg",
         "figure": None, "done": None},
        {"itemId": "n", "kind": "note", "title": "Aim 1,850 kcal", "detail": None,
         "figure": None, "done": None},
    ]  # fmt: skip
    (out,) = hide_blocks([block("list", rows=rows, visible=8)], {rid, mid}, redacting=True)
    got: Any = cast(Any, out["data"])["rows"]
    assert got[0]["title"] == CHECK_IN and got[0]["figure"] is None
    assert got[1]["detail"] is None
    assert "1,850" not in got[2]["title"]
    assert "83.4" not in repr(out) and "74.5" not in repr(out)
