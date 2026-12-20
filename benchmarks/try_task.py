"""Run TOTO on one benchmark task, then run the task's hidden tests on the result.

    uv run python benchmarks/try_task.py slugify
    uv run python benchmarks/try_task.py slugify --setup-only

Each task in `benchmarks/tasks/` has a small starter project in `repo/`, the request in
`request.txt` and tests in `hidden_tests/` that TOTO never sees. The project is copied to
`.toto/tasks/` and gets a git history of its own there.
"""

import asyncio
import logging
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from toto.config import load_config
from toto.diffs import Workspace
from toto.git import git
from toto.graph import CommandCheck
from toto.run import run
from toto.sandbox import CheckResult, SandboxMode, run_check

TASKS = Path(__file__).parent / "tasks"
# -P, -c and --confcutdir: nothing on the branch, such as a file called pytest.py or conftest.py,
# can change how the hidden tests run.
HIDDEN_TESTS = CommandCheck(
    type="command",
    run="python -P -m pytest -q --color=no --tb=short -p no:cacheprovider "
    "-c hidden_tests/pytest.ini --confcutdir=hidden_tests hidden_tests",
)
HIDDEN_SETTINGS = "[pytest]\npythonpath = ..\n"
# The same author and date every time, so a starter project always gets the same commit id.
HISTORY = {
    "GIT_AUTHOR_NAME": "TOTO Benchmark",
    "GIT_AUTHOR_EMAIL": "benchmark@localhost",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_NAME": "TOTO Benchmark",
    "GIT_COMMITTER_EMAIL": "benchmark@localhost",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
}


def set_up(task: str, folder: Path) -> Path:
    """Copy a task's starter project to `folder` and commit it there."""
    shutil.copytree(TASKS / task / "repo", folder)
    git(folder, "init", "--quiet", "--initial-branch=main")
    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "--message=Starter project", env=HISTORY)
    return folder


async def run_hidden_tests(task: str, repo: Path, branch: str, mode: SandboxMode) -> CheckResult:
    """Run the hidden tests on a finished branch, in the sandbox."""
    with tempfile.TemporaryDirectory() as folder:
        project = Path(folder) / "project"
        project.mkdir()
        workspace = Workspace(repo, f"hidden-tests-{os.urandom(3).hex()}")
        try:
            workspace.export(branch, project)
        finally:
            workspace.close(keep_branch=False)
        # Copied in last, so nothing in the branch can replace them.
        shutil.rmtree(project / "hidden_tests", ignore_errors=True)
        shutil.copytree(TASKS / task / "hidden_tests", project / "hidden_tests")
        (project / "hidden_tests" / "pytest.ini").write_text(HIDDEN_SETTINGS, encoding="utf-8")
        return await run_check(HIDDEN_TESTS, project, [], mode)


async def try_task(task: str, repo: Path, parallel: int) -> bool:
    request = (TASKS / task / "request.txt").read_text(encoding="utf-8").strip()
    config = load_config()
    typer.echo(f"== {task}: {request}\n")
    report = await run(request, repo, config, parallel=parallel, on_progress=typer.echo)
    typer.echo(f"\nTOTO says: {'passed' if report.passed else 'failed'} in {report.seconds:.0f} s")
    typer.echo(f"Report: {report.path}")
    if report.problem:
        typer.echo(report.problem)
    if report.branch is None:
        typer.echo("Hidden tests: FAILED, there is nothing to test")
        return False
    hidden = await run_hidden_tests(task, repo, report.branch, config.sandbox)
    typer.echo(f"Hidden tests: {'passed' if hidden.passed else 'FAILED'}\n{hidden.output}")
    return hidden.passed


def main(
    task: Annotated[str, typer.Argument(help="The name of a folder in benchmarks/tasks.")],
    setup_only: Annotated[
        bool, typer.Option("--setup-only", help="Only copy the project.")
    ] = False,
    parallel: Annotated[int, typer.Option(min=1)] = 2,
) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    if not (TASKS / task / "request.txt").is_file():
        names = ", ".join(sorted(path.parent.name for path in TASKS.glob("*/request.txt")))
        raise typer.BadParameter(f"There is no task '{task}'. Tasks: {names}")
    folder = Path(".toto/tasks") / f"{task}-{datetime.now():%Y%m%d-%H%M%S}"
    repo = set_up(task, folder)
    typer.echo(f"Project: {repo}")
    if not setup_only and not asyncio.run(try_task(task, repo, parallel)):
        raise typer.Exit(code=1)


if __name__ == "__main__":
    typer.run(main)
