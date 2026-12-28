"""The staging Compose health checks of the Celery services read /proc and never import the app."""

import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
COMPOSE = yaml.safe_load((REPO / "deploy/docker-compose.yml").read_text())


def _check(service: str) -> str:
    test = COMPOSE["services"][service]["healthcheck"]["test"]
    assert test[0] == "CMD-SHELL"
    return test[1]


def _run(command: str, proc: Path) -> int:
    """Run a check against a fake /proc holding one NUL-separated cmdline per process."""
    # The check's own shell sits in /proc too, so it must not match itself.
    (proc / "1").mkdir()
    (proc / "1" / "cmdline").write_bytes(b"/bin/sh\0-c\0" + command.encode())
    return subprocess.run(["sh", "-c", command.replace("/proc/", f"{proc}/")], check=False, timeout=5).returncode


def _process(proc: Path, pid: int, *argv: str) -> None:
    (proc / str(pid)).mkdir()
    (proc / str(pid) / "cmdline").write_bytes(b"\0".join(arg.encode() for arg in argv) + b"\0")


def _worker(proc: Path, pid: int, node: str) -> None:
    celery = ["/opt/venv/bin/python", "/opt/venv/bin/celery", "-A", "app.main:celery_app", "worker"]
    _process(proc, pid, *celery, "-n", node)


@pytest.mark.parametrize("service", ["celery-worker", "celery-history"])
def test_check_does_not_import_the_app(service: str) -> None:
    command = _check(service)
    assert "celery" not in command
    assert "uv run" not in command


def test_worker_check_names_every_node_worker_sh_starts() -> None:
    started = set(re.findall(r"-n (\w+)@%h", (REPO / "backend/scripts/start/worker.sh").read_text()))
    # ext@%h runs only when an extension declares queues, so the check cannot require it.
    required = started - {"ext"}
    assert required == {"io", "webhook", "cpu"}
    checked = {first + rest for first, rest in re.findall(r"'\[(\w)\](\w+)@%h'", _check("celery-worker"))}
    assert checked == required


@pytest.mark.parametrize(
    ("nodes", "healthy"),
    [
        (["io@%h", "webhook@%h", "cpu@%h"], True),
        (["io@%h", "webhook@%h", "cpu@%h", "ext@%h"], True),
        (["io@%h", "cpu@%h"], False),
        (["webhook@%h", "cpu@%h"], False),
        (["io@%h", "webhook@%h"], False),
        ([], False),
    ],
)
def test_worker_check_needs_all_three_nodes(tmp_path: Path, nodes: list[str], healthy: bool) -> None:
    for pid, node in enumerate(nodes, start=10):
        _worker(tmp_path, pid, node)
    assert (_run(_check("celery-worker"), tmp_path) == 0) is healthy


@pytest.mark.parametrize(("nodes", "healthy"), [(["history@%h"], True), (["io@%h"], False), ([], False)])
def test_history_check_needs_the_history_node(tmp_path: Path, nodes: list[str], healthy: bool) -> None:
    for pid, node in enumerate(nodes, start=10):
        _worker(tmp_path, pid, node)
    assert (_run(_check("celery-history"), tmp_path) == 0) is healthy
