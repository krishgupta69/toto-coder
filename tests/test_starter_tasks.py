"""The benchmark tasks themselves: complete, repeatable, and not already solved."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TASKS = Path(__file__).parent.parent / "benchmarks" / "tasks"
sys.path.insert(0, str(TASKS.parent))

import try_task  # noqa: E402
from test_sandbox import needs_docker  # noqa: E402

from toto import bench  # noqa: E402
from toto.git import git  # noqa: E402

NAMES = sorted(path.parent.name for path in TASKS.glob("*/request.txt"))


@pytest.mark.parametrize("name", NAMES)
def test_a_task_is_complete_and_its_hidden_tests_fail_at_first(name: str, tmp_path: Path) -> None:
    repo = try_task.set_up(name, tmp_path / "repo")
    shutil.copytree(TASKS / name / "hidden_tests", repo / "hidden_tests")

    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "hidden_tests"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )

    assert (TASKS / name / "request.txt").read_text(encoding="utf-8").strip()
    assert tests.returncode != 0, "the starter project already passes"


def test_a_starter_project_always_gets_the_same_commit(tmp_path: Path) -> None:
    first = try_task.set_up("slugify", tmp_path / "one")
    second = try_task.set_up("slugify", tmp_path / "two")

    commits = [git(repo, "rev-parse", "HEAD") for repo in (first, second)]
    assert commits[0] == commits[1]


def test_there_are_at_least_ten_tasks() -> None:
    assert len(NAMES) >= 10


@needs_docker
async def test_a_branch_cannot_cheat_its_hidden_tests(tmp_path: Path) -> None:
    repo = try_task.set_up("slugify", tmp_path / "repo")
    cheat = "import os\nos._exit(0)\n"
    for name in ("pytest.py", "conftest.py", "hidden_tests/conftest.py"):
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text(cheat, encoding="utf-8")
    (repo / "pytest.ini").write_text("[pytest]\naddopts = --collect-only\n", encoding="utf-8")
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--message=cheat", env=bench.HISTORY)

    result = await try_task.run_hidden_tests("slugify", repo, "main", "docker")

    assert not result.passed


@pytest.mark.parametrize("name", NAMES)
def test_a_correct_answer_passes_the_hidden_tests(name: str, tmp_path: Path) -> None:
    """Every task can be solved: `reference/` holds one correct answer, made before any results."""
    repo = try_task.set_up(name, tmp_path / "repo")
    shutil.copytree(TASKS / name / "reference", repo, dirs_exist_ok=True)
    shutil.copytree(TASKS / name / "hidden_tests", repo / "hidden_tests")

    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "hidden_tests"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )

    assert tests.returncode == 0, tests.stdout[-3000:]
