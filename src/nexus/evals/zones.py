"""Time zones in the evals: a few made-up places, for set_timezone."""

from typing import ClassVar


class Zones:
    """A few made-up places and their time zones, for set_timezone."""

    PLACES: ClassVar[dict[str, str]] = {
        "madrid": "Europe/Madrid",
        "barcelona": "Europe/Madrid",
        "spain": "Europe/Madrid",
        "tokyo": "Asia/Tokyo",
        "singapore": "Asia/Singapore",
    }

    async def zone_of(self, place: str) -> str | None:
        wanted = place.casefold()
        return next((z for name, z in self.PLACES.items() if name in wanted), None)
