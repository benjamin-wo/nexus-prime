"""Day-plan templates for the Stage demo: which fixture places a day visits, in order, by basecamp.

Times are starting points; the feasibility check reflows them. Day 1 from Okazaki is timed for the
demo's co-edit beat (see ``tests/unit/unreleased/test_stage_storyboard.py``).
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SlotSpec:
    place_id: str
    start: str
    fixed_start: bool = False
    duration_override: int | None = None


@dataclass(frozen=True, slots=True)
class DayTemplate:
    theme: str
    stops: tuple[SlotSpec, ...]


# Day 1 from Okazaki: the exact 6-stop storyboard day.
DAY_OKAZAKI_STORYBOARD = DayTemplate(
    theme="Okazaki & Higashiyama",
    stops=(
        # Timed for the demo's co-edit beat: moving Kiyomizu-dera above the 12:00 lunch makes
        # it run late, and the feasibility check offers the one-tap shift to 12:45.
        SlotSpec("nanzenji", "07:30", duration_override=45),
        SlotSpec("keage_incline", "08:25", duration_override=30),
        SlotSpec("blue_bottle_nanzenji", "09:00"),
        SlotSpec("heian_shrine", "09:45", duration_override=45),
        SlotSpec("okazaki_lunch", "12:00", fixed_start=True),
        SlotSpec("kiyomizu_dera", "13:35", duration_override=75),
    ),
)

DAY_PHILOSOPHER_GION = DayTemplate(
    theme="Philosopher's Path & Gion",
    stops=(
        SlotSpec("philosophers_path", "08:00"),
        SlotSpec("kyoto_municipal_museum", "10:00", fixed_start=True),  # opens 10:00
        SlotSpec("gion_lunch", "12:00", fixed_start=True),
        SlotSpec("sannenzaka_ninenzaka", "13:45"),
        SlotSpec("yasaka_shrine", "14:45"),
        SlotSpec("gion_shirakawa", "15:45"),
    ),
)

DAY_HIGASHIYAMA = DayTemplate(
    theme="Higashiyama & Gion",
    stops=(
        SlotSpec("kiyomizu_dera", "07:30"),
        SlotSpec("sannenzaka_ninenzaka", "09:15"),
        SlotSpec("arabica_higashiyama", "10:15"),
        SlotSpec("yasaka_shrine", "11:00"),
        SlotSpec("gion_lunch", "12:00", fixed_start=True),
        SlotSpec("gion_shirakawa", "14:00"),
    ),
)

DAY_ARASHIYAMA = DayTemplate(
    theme="Arashiyama",
    stops=(
        SlotSpec("arashiyama_bamboo", "07:30"),
        SlotSpec("tenryuji", "08:45", fixed_start=True),  # opens 08:30
        SlotSpec("arabica_arashiyama", "09:45"),
        SlotSpec("arashiyama_lunch", "12:00", fixed_start=True),
        SlotSpec("kyoto_national_museum", "14:30"),
    ),
)

DAY_NAKAGYO = DayTemplate(
    theme="Nakagyo & Nishiki",
    stops=(
        SlotSpec("weekenders_coffee", "08:00"),
        SlotSpec("nishiki_market", "09:30", fixed_start=True),  # opens 09:30
        SlotSpec("nishiki_lunch", "12:00", fixed_start=True),
        SlotSpec("kyoto_national_museum", "14:00"),
    ),
)

BASECAMP_DAYS: dict[str, tuple[DayTemplate, ...]] = {
    "okazaki": (
        DAY_OKAZAKI_STORYBOARD,
        DAY_PHILOSOPHER_GION,
        DAY_ARASHIYAMA,
        DAY_NAKAGYO,
    ),
    "higashiyama": (
        DAY_HIGASHIYAMA,
        DAY_OKAZAKI_STORYBOARD,
        DAY_ARASHIYAMA,
        DAY_NAKAGYO,
    ),
    "arashiyama": (
        DAY_ARASHIYAMA,
        DAY_OKAZAKI_STORYBOARD,
        DAY_HIGASHIYAMA,
        DAY_NAKAGYO,
    ),
    "nakagyo": (
        DAY_NAKAGYO,
        DAY_OKAZAKI_STORYBOARD,
        DAY_HIGASHIYAMA,
        DAY_ARASHIYAMA,
    ),
}
