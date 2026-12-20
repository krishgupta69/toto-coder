"""The job graph: what the planner returns and the scheduler runs.

The models match the TaskGraph format in docs/ARCHITECTURE.md. They accept a few mistakes a JSON
schema would reject, such as an unknown specialist, so that `validate` can explain all of them at
once. The JSON schema given to the planner is strict.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema, field_validator

SPECIALISTS = ("html", "css", "js", "python", "tests", "docs")
# Git runs hooks and settings from .git as code, and .toto holds TOTO's own run data.
PROTECTED_FOLDERS = {".git", ".toto"}
# These can make git run filters or fetch other repos.
PROTECTED_FILES = {".gitattributes", ".gitmodules"}
TASK_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")  # safe to use in file and branch names


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PytestCheck(_Strict):
    """Run the tests in one file or folder."""

    type: Literal["pytest"]
    path: str


class CommandCheck(_Strict):
    """Run a command in the sandbox. It passes when the exit code is 0."""

    type: Literal["command"]
    run: str


class LintCheck(_Strict):
    """Check that the job's files are well formed."""

    type: Literal["lint"]


Check = Annotated[PytestCheck | CommandCheck | LintCheck, Field(discriminator="type")]


def _require_check(schema: dict[str, Any]) -> None:
    """Make `check` mandatory in the JSON schema, so a planner can't leave it out."""
    check = schema["properties"]["check"]
    schema["properties"]["check"] = next(
        option for option in check["anyOf"] if option.get("type") != "null"
    )
    schema["required"].append("check")


class Task(_Strict):
    """One job for one specialist."""

    model_config = ConfigDict(json_schema_extra=_require_check)

    id: str
    specialist: Annotated[str, WithJsonSchema({"type": "string", "enum": list(SPECIALISTS)})]
    title: str
    files: list[str]
    depends_on: list[str]
    check: Check | None = None

    @field_validator("files")
    @classmethod
    def _clean_paths(cls, files: list[str]) -> list[str]:
        """Write each path one way: forward slashes, no `./` and no doubled slashes.

        A slash at the end is kept, so that `validate` can tell that a folder was meant.
        """
        paths = [file.strip().replace("\\", "/") for file in files]
        return [f"{PurePosixPath(path)}{'/' * path.endswith('/')}" for path in paths]


class TaskGraph(_Strict):
    """A request split into jobs."""

    goal: str
    tasks: list[Task]


def file_key(file: str) -> str:
    """Identify a file for locking.

    Windows and macOS treat `A.py` and `a.py` as one file, and macOS also ignores the two ways
    Unicode can store an accented letter.
    """
    return unicodedata.normalize("NFC", file).casefold()


def validate(graph: TaskGraph, repo: Path) -> list[str]:
    """Return everything wrong with a graph, in words a person or a model can act on."""
    errors = validate_structure(graph)
    # Only needs sound ids and dependencies, so report it together with the other problems.
    too_late = [] if errors else _tests_that_come_too_late(graph, repo)
    folders = {parent for task in graph.tasks for file in task.files for parent in _parents(file)}
    for task in graph.tasks:
        name = f"Task '{task.id}'"
        if not TASK_ID.fullmatch(task.id):
            errors.append(f"{name} needs an id with only letters, digits, - and _.")
        if task.specialist not in SPECIALISTS:
            errors.append(
                f"{name} has unknown specialist '{task.specialist}'. "
                f"Use one of: {', '.join(SPECIALISTS)}."
            )
        if not task.files:
            errors.append(f"{name} lists no files.")
        for file in task.files:
            problem = _path_problem(file, repo)
            if not problem and (file_key(file) in folders or _is_folder(file, repo)):
                problem = "it's a folder, so list the files in it instead"
            if problem:
                errors.append(f"{name} has a bad path '{file}': {problem}.")
        errors += [f"{name} {problem}." for problem in _check_problems(task.check, repo)]
    return errors + too_late


def validate_structure(graph: TaskGraph) -> list[str]:
    """The checks that don't need the repo: ids, dependencies and cycles."""
    if not graph.tasks:
        return ["The plan has no tasks."]
    counts = Counter(task.id for task in graph.tasks)
    errors = [f"Task id '{id_}' is used {n} times." for id_, n in counts.items() if n > 1]
    for task in graph.tasks:
        errors += [
            f"Task '{task.id}' depends on '{needed}', which doesn't exist."
            for needed in task.depends_on
            if needed not in counts
        ]
    cycle = find_cycle(graph)
    if cycle:
        errors.append(f"Tasks wait for each other in a circle: {', '.join(cycle)}.")
    return errors


def find_cycle(graph: TaskGraph) -> list[str]:
    """Return the ids of tasks on or between dependency cycles, in graph order.

    Kahn's algorithm: keep removing tasks that wait for nothing. Whatever is left sits in a cycle
    or waits for one. Doing the same from the other end removes the tasks that only wait.
    """
    ids = {task.id for task in graph.tasks}
    needs: dict[str, set[str]] = {id_: set() for id_ in ids}
    for task in graph.tasks:
        needs[task.id] |= set(task.depends_on) & ids
    stuck = _remove_free(needs)
    needed_by = {id_: {other for other in stuck if id_ in needs[other]} for id_ in stuck}
    stuck = _remove_free(needed_by)
    return list(dict.fromkeys(task.id for task in graph.tasks if task.id in stuck))


def _remove_free(needs: Mapping[str, Iterable[str]]) -> set[str]:
    """Remove tasks that need nothing until none are left to remove. Return the rest."""
    waiting = {id_: set(needed) for id_, needed in needs.items()}
    free = [id_ for id_, needed in waiting.items() if not needed]
    while free:
        done = free.pop()
        del waiting[done]
        for id_, needed in waiting.items():
            if done in needed:
                needed.remove(done)
                if not needed:
                    free.append(id_)
    return set(waiting)


def _tests_that_come_too_late(graph: TaskGraph, repo: Path) -> list[str]:
    """Find jobs whose check needs a test file that nobody has written by then.

    Such a job can never pass, and it is an easy mistake: "write the code" checked by the tests
    that a later job writes.
    """
    tasks = {task.id: task for task in graph.tasks}
    errors = []
    for task in graph.tasks:
        if not isinstance(task.check, PytestCheck) or _check_problems(task.check, repo):
            continue
        path = PurePosixPath(task.check.path.partition("::")[0].replace("\\", "/"))
        done_by_then = {task.id}
        waiting = list(task.depends_on)
        while waiting:
            needed = waiting.pop()
            if needed not in done_by_then:
                done_by_then.add(needed)
                waiting += tasks[needed].depends_on
        written = [PurePosixPath(file) for id_ in done_by_then for file in tasks[id_].files]
        if not (repo / path).exists() and not any(file.is_relative_to(path) for file in written):
            errors.append(
                f"Task '{task.id}' is checked with '{path}', but that file doesn't exist and no "
                "job writes it before then. Use a lint check, or put the test file in this job."
            )
    return errors


def _parents(file: str) -> list[str]:
    """Lock keys of the folders a file is in."""
    return [file_key(str(parent)) for parent in PurePosixPath(file).parents if parent.name]


def _is_folder(file: str, repo: Path) -> bool:
    return file.endswith("/") or (repo / file).is_dir()


def _check_problems(check: Check | None, repo: Path) -> list[str]:
    if check is None:
        return ["has no check"]
    if isinstance(check, CommandCheck) and not check.run.strip():
        return ["has a command check without a command"]
    if isinstance(check, PytestCheck):
        # pytest accepts `file.py::test_name`; only the file part is a path.
        problem = _path_problem(check.path.partition("::")[0], repo)
        return [f"has a bad test path '{check.path}': {problem}"] if problem else []
    return []


def _path_problem(file: str, repo: Path) -> str | None:
    """Say why a path isn't safe to use inside the repo, or return None if it is.

    Paths are read the Windows way and the Unix way, because a plan made on one system may run on
    another: `C:/x` looks harmless on Linux.
    """
    windows, posix = PureWindowsPath(file), PurePosixPath(file.replace("\\", "/"))
    if file.strip() in ("", "."):
        return "it's empty"
    if windows.drive or windows.root or posix.is_absolute():
        return "it must be relative to the repo"
    if ".." in posix.parts:
        return "'..' isn't allowed"
    if any(ord(character) < 32 or character in '<>:"|?*' for character in file):
        return "it has characters that aren't allowed in file names"
    # Windows ignores dots and spaces at the end of a name, so `.git.` is `.git`.
    if any(part.rstrip(". ").casefold() in PROTECTED_FOLDERS for part in posix.parts):
        return "that folder is off limits"
    if posix.name.rstrip(". ").casefold() in PROTECTED_FILES:
        return "TOTO doesn't change git's own settings files"
    # Resolving follows links and Windows short names such as `GIT~1`.
    root = repo.resolve()
    real = (root / posix).resolve()
    if not real.is_relative_to(root):
        return "it leads outside the repo through a link"
    if any(part.casefold() in PROTECTED_FOLDERS for part in real.relative_to(root).parts):
        return "that folder is off limits"
    return None
