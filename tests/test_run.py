"""Whole runs with scripted models. The sandbox is faked, except in one test that runs pytest."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from toto import devices as devices_module
from toto import run as run_module
from toto.config import TotoConfig
from toto.graph import Check, LintCheck
from toto.models.client import FakeModelClient, ModelError
from toto.report import RunReport
from toto.run import run
from toto.sandbox import CheckResult, SandboxError

APPROVED = json.dumps({"approve": True, "summary": "Looks right.", "fixes": []})
OK = CheckResult(passed=True, exit_code=0, output="", seconds=0.1)
FAILED = CheckResult(passed=False, exit_code=1, output="assert 1 == 2", seconds=0.1)


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
    command = ["git", "-C", str(repo), *identity, *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "app.py").write_bytes(b"x = 1\n")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", ".")
    git(folder, "commit", "-q", "-m", "start")
    return folder


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> list[CheckResult]:
    """Results for the next checks, in order. Every check after those passes."""
    results: list[CheckResult] = []
    seen: list[Check] = []

    async def fake_check(check: Check, *args: Any) -> CheckResult:
        seen.append(check)
        return results.pop(0) if results else OK

    monkeypatch.setattr(devices_module, "run_check", fake_check)
    monkeypatch.setattr(run_module, "ensure_ready", lambda mode: None)
    return results


def task(id_: str, *files: str, needs: tuple[str, ...] = (), check: Any = None) -> dict[str, Any]:
    return {
        "id": id_,
        "specialist": "python",
        "title": f"Do {id_}",
        "files": list(files),
        "depends_on": list(needs),
        "check": check or {"type": "lint"},
    }


def plan(*tasks: dict[str, Any]) -> str:
    return json.dumps({"goal": "test", "tasks": list(tasks)})


def change_x(old: int, new: int) -> str:
    return f"--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = {old}\n+x = {new}\n"


def create(file: str, line: str) -> str:
    return f"--- /dev/null\n+++ b/{file}\n@@ -0,0 +1 @@\n+{line}\n"


async def do_run(
    repo: Path, planner: list[Any], worker: list[Any], parallel: int = 2, **config: Any
) -> tuple[RunReport, FakeModelClient, FakeModelClient]:
    planner_client, worker_client = FakeModelClient(planner), FakeModelClient(worker)
    report = await run(
        "Change x",
        repo,
        TotoConfig(**config),
        parallel=parallel,
        planner=planner_client,
        worker=worker_client,
    )
    return report, planner_client, worker_client


async def test_a_run_from_request_to_report(repo: Path, checks: list[CheckResult]) -> None:
    report, planner, worker = await do_run(
        repo,
        [plan(task("t1", "app.py"), task("t2", "new.py", needs=("t1",))), APPROVED],
        [change_x(1, 2), create("new.py", "from app import x")],
    )

    assert report.passed
    assert report.branch is not None
    assert git(repo, "show", f"{report.branch}:app.py") == "x = 2"
    assert git(repo, "log", "--format=%s", f"main..{report.branch}").split("\n") == [
        "t2: Do t2",
        "t1: Do t1",
    ]
    # The user's own files and branch are as they were.
    assert (repo / "app.py").read_text() == "x = 1\n"
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo, "worktree", "list").count("\n") == 0
    # The second job saw what the first one did, and the review saw everything.
    assert "+x = 2" in worker.requests[1].messages[1]["content"]
    assert "+from app import x" in planner.requests[1].messages[1]["content"]

    assert report.path == repo / ".toto" / "runs" / report.id / "report.md"
    text = report.path.read_text(encoding="utf-8")
    for part in (
        "**Result: passed**",
        "Change x",
        report.branch,
        "| t1 | python |",
        "Looks right.",
    ):
        assert part in text


async def test_a_failed_check_goes_back_with_the_error(
    repo: Path, checks: list[CheckResult]
) -> None:
    checks += [FAILED]
    report, _, worker = await do_run(
        repo, [plan(task("t1", "app.py")), APPROVED], [change_x(1, 5), change_x(1, 2)]
    )

    assert report.passed
    assert len(report.jobs[0].attempts) == 2
    retry = worker.requests[1].messages[1]["content"]
    assert "assert 1 == 2" in retry
    assert "+x = 5" in retry
    assert "app.py now:\n```\nx = 1\n```" in retry  # the failed try left nothing behind


async def test_a_job_gets_two_retries_and_then_others_still_run(
    repo: Path, checks: list[CheckResult]
) -> None:
    checks += [FAILED, FAILED, FAILED]
    report, planner, worker = await do_run(
        repo,
        [plan(task("t1", "app.py"), task("t2", "b.py", needs=("t1",)), task("t3", "c.py"))],
        [change_x(1, 5), change_x(1, 6), change_x(1, 7), create("c.py", "c = 3")],
        parallel=1,
    )

    outcomes = {job.task.id: job.outcome for job in report.jobs}
    assert not report.passed
    assert outcomes == {"t1": "failed", "t2": "skipped", "t3": "finished"}
    assert git(repo, "show", f"{report.branch}:app.py") == "x = 1"
    assert git(repo, "show", f"{report.branch}:c.py") == "c = 3"
    assert len(planner.requests) == 1  # no review of unfinished work
    assert "## What went wrong" in (report.path or Path()).read_text(encoding="utf-8")


async def test_a_diff_that_does_not_apply_is_retried(repo: Path, checks: list[CheckResult]) -> None:
    report, _, worker = await do_run(
        repo, [plan(task("t1", "app.py")), APPROVED], [change_x(9, 2), change_x(1, 2)]
    )

    assert report.passed
    assert "This line from the diff isn't in app.py" in worker.requests[1].messages[1]["content"]


async def test_a_check_the_sandbox_cannot_run_becomes_a_lint_check(
    repo: Path, monkeypatch: pytest.MonkeyPatch, checks: list[CheckResult]
) -> None:
    used: list[Check] = []

    async def fake_check(check: Check, *args: Any) -> CheckResult:
        used.append(check)
        missing = CheckResult(passed=False, exit_code=127, output="npx: not found", seconds=0)
        return OK if isinstance(check, LintCheck) else missing

    monkeypatch.setattr(devices_module, "run_check", fake_check)
    command = {"type": "command", "run": "npx something"}

    report, _, _ = await do_run(
        repo, [plan(task("t1", "app.py", check=command)), APPROVED], [change_x(1, 2)]
    )

    assert report.passed
    assert [check.type for check in used] == ["command", "lint"]
    assert "only linted" in report.jobs[0].note


async def test_the_review_can_ask_for_a_fix(repo: Path, checks: list[CheckResult]) -> None:
    review = {"approve": False, "summary": "x should be 3.", "fixes": [task("whatever", "app.py")]}
    report, _, _ = await do_run(
        repo, [plan(task("t1", "app.py")), json.dumps(review)], [change_x(1, 2), change_x(2, 3)]
    )

    assert report.passed
    assert [job.task.id for job in report.jobs] == ["t1", "fix1"]
    assert git(repo, "show", f"{report.branch}:app.py") == "x = 3"


async def test_a_fix_that_breaks_a_check_is_undone(repo: Path, checks: list[CheckResult]) -> None:
    review = {"approve": False, "summary": "Change it.", "fixes": [task("f", "app.py")]}
    checks += [OK, OK, FAILED]  # the job, the fix, and then the job's check again
    report, _, _ = await do_run(
        repo, [plan(task("t1", "app.py")), json.dumps(review)], [change_x(1, 2), change_x(2, 3)]
    )

    assert report.passed
    assert git(repo, "show", f"{report.branch}:app.py") == "x = 2"
    assert "undone" in report.review_notes[0]


async def test_jobs_that_only_work_alone_fail_the_run(
    repo: Path, checks: list[CheckResult]
) -> None:
    checks += [OK, OK, OK, FAILED]  # both jobs, then both checks on the combined result
    report, planner, _ = await do_run(
        repo,
        [plan(task("t1", "app.py"), task("t2", "b.py", needs=("t1",))), APPROVED],
        [change_x(1, 2), create("b.py", "b = 1")],
    )

    assert not report.passed
    assert "don't work together" in report.problem
    assert "assert 1 == 2" in planner.requests[1].messages[1]["content"]


async def test_an_unusable_review_does_not_fail_checked_work(
    repo: Path, checks: list[CheckResult]
) -> None:
    report, _, _ = await do_run(repo, [plan(task("t1", "app.py")), "??"], [change_x(1, 2)])

    assert report.passed
    assert "no usable review" in report.review_notes[0]


@pytest.mark.parametrize("planner", [["bad", "bad"], [ModelError("Ollama is off")]])
async def test_no_plan_leaves_no_branch(
    repo: Path, checks: list[CheckResult], planner: list[Any]
) -> None:
    report, _, _ = await do_run(repo, planner, [])

    assert not report.passed
    assert report.branch is None
    assert report.problem
    assert git(repo, "branch", "--format=%(refname:short)") == "main"


async def test_a_broken_sandbox_stops_before_anything_starts(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def not_ready(mode: str) -> None:
        raise SandboxError("Docker isn't running")

    monkeypatch.setattr(run_module, "ensure_ready", not_ready)

    with pytest.raises(SandboxError):
        await do_run(repo, [], [])
    assert not (repo / ".toto").exists()


async def test_a_whole_run_with_real_pytest_checks(repo: Path) -> None:
    check = {"type": "pytest", "path": "tests/test_app.py"}
    wrong = create("tests/test_app.py", "from app import x; assert x == 1")
    right = (
        "--- /dev/null\n+++ b/tests/test_app.py\n@@ -0,0 +1,4 @@\n"
        "+from app import x\n+\n+def test_x():\n+    assert x == 2\n"
    )
    report, _, worker = await do_run(
        repo,
        [
            plan(task("t1", "app.py"), task("t2", "tests/test_app.py", needs=("t1",), check=check)),
            APPROVED,
        ],
        [change_x(1, 2), wrong, right],
        sandbox="local",
    )

    assert report.passed, report.problem
    assert "assert 2 == 1" in worker.requests[2].messages[1]["content"]


async def test_control_codes_from_the_model_never_reach_the_terminal(
    repo: Path, checks: list[CheckResult]
) -> None:
    evil = task("t1", "app.py") | {"title": "\x1b]0;hacked\x07\x1b[2JDo it"}
    shown: list[str] = []

    report = await run(
        "Change x",
        repo,
        TotoConfig(),
        planner=FakeModelClient([plan(evil), APPROVED.replace("Looks", "\\u001b[31mLooks")]),
        worker=FakeModelClient([change_x(1, 2)]),
        on_progress=shown.append,
    )

    assert report.path is not None
    everything = "".join(shown) + report.path.read_text(encoding="utf-8")
    everything += git(repo, "log", "--format=%B", str(report.branch))
    assert "Do it" in everything
    assert "\x1b" not in everything
    assert "\x07" not in everything


@pytest.mark.parametrize(
    ("output", "line"),
    [
        ("F [100%]\nE   assert 1 == 2\nE    + where 1\n1 failed", "assert 1 == 2"),
        ("Traceback\n\nValueError: no\n", "ValueError: no"),
        ("", "it printed nothing"),
    ],
)
def test_the_key_line_of_a_failed_check(output: str, line: str) -> None:
    assert run_module._key_line(output) == line
