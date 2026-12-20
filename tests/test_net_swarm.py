"""A coordinator and real worker processes on this computer: the Day 5 protocol from end to end.

The workers are separate Python processes that speak the real protocol over HTTP, with a scripted
model. Killing one is what happens when a laptop is closed or leaves the Wi-Fi.
"""

import asyncio
import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from toto import devices as devices_module
from toto import run as run_module
from toto.config import TotoConfig
from toto.devices import LocalDevices
from toto.models.client import FakeModelClient
from toto.net.coordinator import Running, serving
from toto.net.pairing import PairingStore
from toto.net.worker_daemon import http_client, pair
from toto.run import run
from toto.sandbox import CheckResult

HELPER = Path(__file__).parent / "net_worker.py"
APPROVED = json.dumps({"approve": True, "summary": "Looks right.", "fixes": []})


def job(id_: str, file: str, *needs: str) -> dict[str, Any]:
    return {
        "id": id_,
        "specialist": "python",
        "title": f"Write {file}",
        "files": [file],
        "depends_on": list(needs),
        "check": {"type": "lint"},
    }


PLAN = json.dumps(
    {
        "goal": "four files",
        "tasks": [
            job("t1", "a.py"),
            job("t2", "b.py"),
            job("t3", "c.py", "t1"),
            job("t4", "d.py", "t2"),
        ],
    }
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "README.md").write_text("A test project.\n", encoding="utf-8")
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "start"]):
        subprocess.run(["git", "-C", str(folder), *identity, *args], check=True)
    return folder


@pytest.fixture
def passing_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def passed(*args: Any) -> CheckResult:
        return CheckResult(passed=True, exit_code=0, output="", seconds=0)

    monkeypatch.setattr(devices_module, "run_check", passed)
    monkeypatch.setattr(run_module, "ensure_ready", lambda mode: None)


@pytest.fixture
def processes() -> Iterator[list[subprocess.Popen[bytes]]]:
    started: list[subprocess.Popen[bytes]] = []
    yield started
    for process in started:
        process.kill()
        process.wait()


async def start_worker(
    running: Running, folder: Path, mode: str, processes: list[subprocess.Popen[bytes]]
) -> subprocess.Popen[bytes]:
    code = running.coordinator.pairing.new()
    async with http_client() as http:
        await pair(running.url, code, folder.name, PairingStore(folder, use_keyring=False), http)
    log = (folder / "log.txt").open("wb")
    process = subprocess.Popen(
        [sys.executable, str(HELPER), str(folder), mode], stdout=log, stderr=subprocess.STDOUT
    )
    processes.append(process)
    return process


def status(running: Running, name: str) -> str:
    return next((d.status for d in running.coordinator.book.devices() if d.name == name), "")


async def until(condition: Callable[[], bool], timeout: float = 30) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not condition():
        assert loop.time() < deadline, "timed out"
        await asyncio.sleep(0.05)


async def test_a_run_finishes_when_a_worker_dies_mid_job(
    repo: Path,
    tmp_path: Path,
    passing_checks: None,
    processes: list[subprocess.Popen[bytes]],
) -> None:
    # This computer only runs checks, so every job has to be written by a worker.
    config = TotoConfig(sandbox="local", network={"heartbeat_s": 0.5, "roles": ["test-runner"]})
    here = LocalDevices(FakeModelClient([]), "local")
    async with serving(
        config, here=here, host="127.0.0.1", port=0, folder=tmp_path / "coord", announce=False
    ) as running:
        slow = await start_worker(running, tmp_path / "slow", "hang", processes)
        await until(lambda: status(running, "slow") == "idle")
        planner, idle = FakeModelClient([PLAN, APPROVED]), FakeModelClient([])
        work = asyncio.create_task(
            run(
                "Write four files",
                repo,
                config,
                planner=planner,
                worker=idle,
                devices=running.devices,
            )
        )
        await until(lambda: status(running, "slow") == "working")
        await start_worker(running, tmp_path / "fast", "write", processes)

        slow.kill()  # mid-job, without a word to the coordinator

        report = await asyncio.wait_for(work, timeout=60)
        assert status(running, "slow") == "lost"

    assert report.passed, report.problem
    assert [job.outcome for job in report.jobs] == ["finished"] * 4
    assert {attempt.device for job in report.jobs for attempt in job.attempts} == {"fast"}
    assert all(len(job.attempts) == 1 for job in report.jobs)
    assert report.path is not None
    assert report.path.read_text(encoding="utf-8").count("Written by: fast.") == 4


async def test_two_workers_share_the_jobs(
    repo: Path,
    tmp_path: Path,
    passing_checks: None,
    processes: list[subprocess.Popen[bytes]],
) -> None:
    config = TotoConfig(sandbox="local", network={"heartbeat_s": 0.5, "roles": ["test-runner"]})
    here = LocalDevices(FakeModelClient([]), "local")
    async with serving(
        config, here=here, host="127.0.0.1", port=0, folder=tmp_path / "coord", announce=False
    ) as running:
        for name in ("one", "two"):
            await start_worker(running, tmp_path / name, "write", processes)
        await until(lambda: status(running, "one") == status(running, "two") == "idle")
        planner, idle = FakeModelClient([PLAN, APPROVED]), FakeModelClient([])

        report = await asyncio.wait_for(
            run(
                "Write four files",
                repo,
                config,
                planner=planner,
                worker=idle,
                devices=running.devices,
            ),
            timeout=60,
        )

    assert report.passed, report.problem
    assert {attempt.device for job in report.jobs for attempt in job.attempts} <= {"one", "two"}
