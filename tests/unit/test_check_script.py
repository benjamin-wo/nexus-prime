"""``scripts/check.sh`` runs what GitHub runs: a check added to ci.yml and not to the script would
pass here and fail there."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
# Setting a machine up, and one check that is advice only (``continue-on-error``).
NOT_CHECKS = ("uv sync", "npm ci", "npx playwright install", "npx expo-doctor")


def test_every_command_in_ci_is_in_the_script() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    script = (ROOT / "scripts/check.sh").read_text()
    commands = [c.strip() for c in re.findall(r"^\s*(?:- )?run: (?!\|)(.+)$", ci, re.M)]
    checks = [c for c in commands if not c.startswith(NOT_CHECKS)]
    assert len(checks) >= 9  # the pattern still finds them
    assert [c for c in checks if c not in script] == []


def test_the_multi_line_step_is_in_the_script_too() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    script = (ROOT / "scripts/check.sh").read_text()
    assert ci.count("run: |") == 1  # a new one needs its own line in the script
    for part in ("dist/lab.html", "data-lab-example|data-lab-ready"):
        assert part in ci and part in script
