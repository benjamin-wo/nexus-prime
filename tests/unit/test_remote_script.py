"""deploy/remote.sh's switches for Spaces, run against a stand-in for docker and curl."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "deploy" / "remote.sh"

DOCKER = """#!/bin/sh
echo "$@" >> "$CALLS"
case "$*" in
  *INSERT*) ;;
  *"count(*) FROM users"*) echo "$OWNERS" ;;
  *"count(*) FROM user_features"*) echo 1 ;;
  *"up -d app"*) echo "Container app Started" ;;
esac
"""


@pytest.fixture
def server(tmp_path: Path) -> Path:
    (tmp_path / "deploy").mkdir()
    (tmp_path / "bin").mkdir()
    for name, body in (("docker", DOCKER), ("curl", "#!/bin/sh\nexit 0\n")):
        tool = tmp_path / "bin" / name
        tool.write_text(body)
        tool.chmod(0o755)
    text = SCRIPT.read_text().replace("DIR=/opt/kaya\n", f"DIR={tmp_path}\n")
    (tmp_path / "remote.sh").write_text(text)
    return tmp_path


def run(server: Path, action: str, env: str, owners: str = "1") -> tuple[int, str, str, str]:
    """The exit code, what was printed, the .env afterwards and the docker calls."""
    (server / "deploy" / ".env").write_text(env)
    (server / "calls").write_text("")
    done = subprocess.run(  # noqa: S603 - the repo's own script
        ["/bin/bash", str(server / "remote.sh")],
        env={
            "PATH": f"{server / 'bin'}:{os.environ['PATH']}",
            "KAYA_REMOTE_COPY": "1",  # already the copy: it leaves /tmp alone
            "SSH_ORIGINAL_COMMAND": action,
            "CALLS": str(server / "calls"),
            "OWNERS": owners,
        },
        capture_output=True,
        text=True,
        timeout=20,
    )
    after = (server / "deploy" / ".env").read_text()
    return done.returncode, done.stdout, after, (server / "calls").read_text()


def test_spaces_on_adds_the_switch_and_keeps_the_other_settings(server: Path) -> None:
    code, out, env, calls = run(server, "spaces-on", "SITE_ADDRESS=x.test\nSECRET=a/b&c")
    assert code == 0 and "accounts with spaces on: 1" in out and "healthy" in out
    assert env.split() == ["SITE_ADDRESS=x.test", "SECRET=a/b&c", "SPACES_ENABLED=true"]
    assert "WHERE role = 'owner'" in calls and "up -d app" in calls
    assert "a/b&c" not in out  # the log is public


def test_spaces_on_changes_a_switch_that_is_there_and_off_turns_it_back(server: Path) -> None:
    before = "SITE_ADDRESS=x.test\nSPACES_ENABLED=false\nLAST=1\n"
    assert run(server, "spaces-on", before)[2] == before.replace("false", "true")
    code, _, env, calls = run(server, "spaces-off", before.replace("false", "true"))
    assert code == 0 and env == before
    assert "DELETE" not in calls and "psql" not in calls


@pytest.mark.parametrize("owners", ["0", "2"])
def test_spaces_on_changes_nothing_unless_there_is_one_owner(server: Path, owners: str) -> None:
    before = "SITE_ADDRESS=x.test\n"
    code, out, env, calls = run(server, "spaces-on", before, owners)
    assert code == 1 and f"found {owners}; nothing changed" in out
    assert env == before and "INSERT" not in calls and "up -d" not in calls
