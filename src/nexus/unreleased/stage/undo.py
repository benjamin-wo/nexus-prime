"""Per-connection undo history for Stage screens: the last few versions before each patch."""

from collections import deque

from nexus.unreleased.stage.schemas import StageScreen

UNDO_DEPTH = 5


class UndoLog:
    """The last ``depth`` previous versions of each screen, newest popped first."""

    def __init__(self, depth: int = UNDO_DEPTH) -> None:
        self._depth = depth
        self._versions: dict[str, deque[StageScreen]] = {}

    def record(self, screen: StageScreen) -> None:
        """Remember ``screen`` as a version to go back to."""
        versions = self._versions.setdefault(screen.screen_id, deque(maxlen=self._depth))
        versions.append(screen)

    def pop(self, screen_id: str) -> StageScreen | None:
        """The most recently recorded version of the screen, removed; None when empty."""
        versions = self._versions.get(screen_id)
        if not versions:
            return None
        screen = versions.pop()
        if not versions:
            del self._versions[screen_id]
        return screen

    def depth(self, screen_id: str) -> int:
        return len(self._versions.get(screen_id, ()))

    def clear(self) -> None:
        self._versions.clear()
