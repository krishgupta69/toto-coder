"""Every rule a job graph has to follow."""

import sys
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from toto.graph import (
    SPECIALISTS,
    CommandCheck,
    LintCheck,
    PytestCheck,
    Task,
    TaskGraph,
    file_key,
    find_cycle,
    validate,
)

ARCHITECTURE_EXAMPLE: dict[str, Any] = {
    "goal": "Add a signup page with email confirmation",
    "tasks": [
        {
            "id": "t1",
            "specialist": "html",
            "title": "Signup page structure",
            "files": ["signup.html"],
            "depends_on": [],
            "check": {"type": "command", "run": "npx html-validate signup.html"},
        },
        {
            "id": "t2",
            "specialist": "css",
            "title": "Style signup page",
            "files": ["signup.css"],
            "depends_on": ["t1"],
            "check": {"type": "lint"},
        },
        {
            "id": "t3",
            "specialist": "python",
            "title": "POST /signup endpoint",
            "files": ["api/signup.py", "tests/test_signup.py"],
            "depends_on": [],
            "check": {"type": "pytest", "path": "tests/test_signup.py"},
        },
    ],
}


def task(id_: str, *depends_on: str, **changes: Any) -> Task:
    fields: dict[str, Any] = {
        "id": id_,
        "specialist": "python",
        "title": f"Job {id_}",
        "files": [f"{id_}.py"],
        "depends_on": list(depends_on),
        "check": LintCheck(type="lint"),
    }
    return Task(**(fields | changes))


def graph(*tasks: Task) -> TaskGraph:
    return TaskGraph(goal="test", tasks=list(tasks))


def only_error(graph_: TaskGraph, repo: Path) -> str:
    errors = validate(graph_, repo)
    assert len(errors) == 1, errors
    return errors[0]


def test_the_example_in_the_docs_is_valid(tmp_path: Path) -> None:
    example = TaskGraph.model_validate(ARCHITECTURE_EXAMPLE)

    assert validate(example, tmp_path) == []
    assert example.model_dump() == ARCHITECTURE_EXAMPLE
    jsonschema.validate(ARCHITECTURE_EXAMPLE, TaskGraph.model_json_schema())


@pytest.mark.parametrize(
    "change", [{"specialist": "wizard"}, {"check": None}, {"check": {"type": "pytest"}}]
)
def test_the_schema_for_the_planner_is_strict(change: dict[str, Any]) -> None:
    bad = {"goal": "x", "tasks": [ARCHITECTURE_EXAMPLE["tasks"][0] | change]}

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, TaskGraph.model_json_schema())


def test_a_diamond_is_valid(tmp_path: Path) -> None:
    diamond = graph(task("a"), task("b", "a"), task("c", "a"), task("d", "b", "c"))

    assert validate(diamond, tmp_path) == []


def test_no_tasks(tmp_path: Path) -> None:
    assert only_error(graph(), tmp_path) == "The plan has no tasks."


def test_duplicate_ids(tmp_path: Path) -> None:
    doubled = graph(task("a"), task("a", files=["other.py"]))

    assert only_error(doubled, tmp_path) == "Task id 'a' is used 2 times."


def test_unknown_dependency(tmp_path: Path) -> None:
    error = only_error(graph(task("a", "ghost")), tmp_path)

    assert error == "Task 'a' depends on 'ghost', which doesn't exist."


@pytest.mark.parametrize(
    ("tasks", "cycle"),
    [
        ([task("a", "a")], ["a"]),
        ([task("a", "b"), task("b", "a")], ["a", "b"]),
        ([task("a", "c"), task("b", "a"), task("c", "b")], ["a", "b", "c"]),
        ([task("start"), task("a", "start", "b"), task("b", "a"), task("end", "b")], ["a", "b"]),
    ],
    ids=["itself", "pair", "ring", "only the circle is named"],
)
def test_cycles(tasks: list[Task], cycle: list[str], tmp_path: Path) -> None:
    assert find_cycle(graph(*tasks)) == cycle
    assert only_error(graph(*tasks), tmp_path) == (
        f"Tasks wait for each other in a circle: {', '.join(cycle)}."
    )


@pytest.mark.parametrize(
    ("file", "problem"),
    [
        ("/etc/passwd", "relative to the repo"),
        ("C:/Windows/x.py", "relative to the repo"),
        ("C:x.py", "relative to the repo"),
        ("\\\\server\\share\\x.py", "relative to the repo"),
        ("../outside.py", "'..' isn't allowed"),
        ("a/../../outside.py", "'..' isn't allowed"),
        ("a\\..\\..\\outside.py", "'..' isn't allowed"),
        ("", "it's empty"),
        (".", "it's empty"),
        (".git/hooks/pre-commit", "off limits"),
        (".GIT/config", "off limits"),
        (".git./config", "off limits"),
        ("sub/.git/config", "off limits"),
        (".toto/runs/x", "off limits"),
        (".gitattributes", "git's own settings"),
        ("docs/.GitModules", "git's own settings"),
        ("a.py:stream", "aren't allowed in file names"),
        ("a\nb.py", "aren't allowed in file names"),
    ],
)
def test_unsafe_paths(file: str, problem: str, tmp_path: Path) -> None:
    assert problem in only_error(graph(task("a", files=[file])), tmp_path)


def test_a_link_that_leaves_the_repo(tmp_path: Path) -> None:
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    if sys.platform == "win32":
        import _winapi

        # Unlike symlinks, junctions need no special rights on Windows.
        _winapi.CreateJunction(str(outside), str(repo / "link"))
    else:
        (repo / "link").symlink_to(outside, target_is_directory=True)

    assert "through a link" in only_error(graph(task("a", files=["link/x.py"])), repo)


def test_a_new_file_in_a_new_folder_is_fine(tmp_path: Path) -> None:
    assert validate(graph(task("a", files=[".github/workflows/new.yml"])), tmp_path) == []


@pytest.mark.parametrize("folder", ["tests/", "tests", "new/", "Tests"])
def test_a_folder_is_not_a_file(folder: str, tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "Tests").mkdir(exist_ok=True)

    assert "it's a folder" in only_error(graph(task("a", files=[folder])), tmp_path)


def test_a_file_cannot_also_be_the_folder_of_another_jobs_file(tmp_path: Path) -> None:
    mixed = graph(task("a", files=["api"]), task("b", files=["API/signup.py"]))

    assert only_error(mixed, tmp_path).startswith("Task 'a' has a bad path 'api': it's a folder")


@pytest.mark.parametrize("id_", ["", "../x", "a b", "x" * 41])
def test_ids_must_be_safe_in_file_names(id_: str, tmp_path: Path) -> None:
    bad = graph(task(id_, files=["a.py"]))

    assert "needs an id with only letters" in only_error(bad, tmp_path)


def test_unknown_specialist(tmp_path: Path) -> None:
    error = only_error(graph(task("a", specialist="wizard")), tmp_path)

    assert "unknown specialist 'wizard'" in error
    assert all(specialist in error for specialist in SPECIALISTS)


def test_no_files(tmp_path: Path) -> None:
    assert only_error(graph(task("a", files=[])), tmp_path) == "Task 'a' lists no files."


@pytest.mark.parametrize(
    ("check", "problem"),
    [
        (None, "has no check"),
        (CommandCheck(type="command", run="  "), "without a command"),
        (PytestCheck(type="pytest", path="../tests"), "bad test path"),
    ],
)
def test_missing_or_useless_checks(check: Any, problem: str, tmp_path: Path) -> None:
    assert problem in only_error(graph(task("a", check=check)), tmp_path)


def test_all_errors_are_reported_together(tmp_path: Path) -> None:
    bad = graph(task("a", "ghost", specialist="wizard", files=["../x"], check=None))

    assert len(validate(bad, tmp_path)) == 4


# Tests that don't exist yet


def pytest_check(path: str) -> PytestCheck:
    return PytestCheck(type="pytest", path=path)


def test_a_check_cannot_use_tests_a_later_job_writes(tmp_path: Path) -> None:
    late = graph(
        task("code", check=pytest_check("tests/test_x.py")),
        task("tests", "code", files=["tests/test_x.py"], check=pytest_check("tests/test_x.py")),
    )

    error = only_error(late, tmp_path)

    assert error.startswith("Task 'code' is checked with 'tests/test_x.py'")


def test_late_tests_are_reported_together_with_other_errors(tmp_path: Path) -> None:
    bad = graph(task("a", files=["../x"], check=pytest_check("tests/test_x.py")))

    errors = validate(bad, tmp_path)

    assert len(errors) == 2
    assert "'..' isn't allowed" in errors[0]
    assert "is checked with" in errors[1]


def test_tests_from_this_job_an_earlier_job_or_the_repo_are_fine(tmp_path: Path) -> None:
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "test_old.py").touch()
    good = graph(
        task("own", files=["tests/test_own.py"], check=pytest_check("tests/test_own.py::test_a")),
        task("middle", "own"),
        task("earlier", "middle", check=pytest_check("tests/test_own.py")),
        task("folder", "own", check=pytest_check("tests")),
        task("repo", check=pytest_check("old/test_old.py")),
    )

    assert validate(good, tmp_path) == []


# File names


@pytest.mark.parametrize(
    "spelling", ["./api/a.py", "api//a.py", "api\\a.py", " api/a.py ", "API/A.py"]
)
def test_spellings_of_one_file_share_a_lock(spelling: str) -> None:
    assert file_key(task("x", files=[spelling]).files[0]) == file_key("api/a.py")


def test_both_ways_to_store_an_accent_share_a_lock() -> None:
    assert file_key("caf\u00e9.py") == file_key("cafe\u0301.py")
