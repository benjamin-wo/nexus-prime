"""Migrations form one chain: with two heads ``alembic upgrade head`` fails and, since the
server migrates when it starts, the app would not come up after a deploy."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[2]


def test_migrations_have_one_head() -> None:
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    heads = ScriptDirectory.from_config(config).get_heads()
    assert len(heads) == 1, (
        f"two migrations follow the same one (heads: {', '.join(sorted(heads))}); set the newer "
        "one's down_revision to the head already on main"
    )
