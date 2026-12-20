"""The planner with scripted replies."""

from pathlib import Path

import pytest

from toto.graph import Check, LintCheck, PytestCheck, Task, TaskGraph, validate
from toto.models.client import FakeModelClient, ModelError
from toto.planner import PlanError, merge_tests_into_code, plan
from toto.prompts import build_messages


def graph_json(*depends_on: str) -> str:
    task = Task(
        id="t1",
        specialist="python",
        title="Add slugify()",
        files=["slugify.py"],
        depends_on=list(depends_on),
        check=LintCheck(type="lint"),
    )
    return TaskGraph(goal="slugify", tasks=[task]).model_dump_json()


async def test_a_good_plan_needs_one_request(tmp_path: Path) -> None:
    client = FakeModelClient([graph_json()])

    graph = await plan("Add slugify", "the repo context", client, tmp_path)

    assert [task.id for task in graph.tasks] == ["t1"]
    (request,) = client.requests
    assert request.json_schema == TaskGraph.model_json_schema()
    assert request.messages[0]["content"].endswith("the repo context")
    assert request.messages[1]["content"].endswith("Request: Add slugify")


async def test_a_bad_plan_is_retried_with_its_errors(tmp_path: Path) -> None:
    client = FakeModelClient([graph_json("ghost"), graph_json()])

    graph = await plan("Add slugify", "context", client, tmp_path)

    assert graph.tasks[0].depends_on == []
    first, second = (request.messages for request in client.requests)
    assert second[: len(first)] == first
    assert [message["role"] for message in second] == ["system", "user", "assistant", "user"]
    assert second[2]["content"] == graph_json("ghost")
    assert "depends on 'ghost', which doesn't exist" in second[3]["content"]


async def test_an_unreadable_reply_is_retried_too(tmp_path: Path) -> None:
    client = FakeModelClient(["not json", graph_json()])

    await plan("Add slugify", "context", client, tmp_path)

    retry = client.requests[1].messages
    assert [message["role"] for message in retry] == ["system", "user"]
    assert "Request: Add slugify" in retry[1]["content"]
    assert "not valid JSON" in retry[1]["content"]


async def test_two_bad_plans_are_an_error_that_says_why(tmp_path: Path) -> None:
    client = FakeModelClient([graph_json("ghost"), graph_json("phantom")])

    with pytest.raises(PlanError, match="depends on 'phantom'"):
        await plan("Add slugify", "context", client, tmp_path)

    assert len(client.requests) == 2


async def test_a_server_problem_is_not_retried(tmp_path: Path) -> None:
    client = FakeModelClient([ModelError("server is off"), graph_json()])

    with pytest.raises(ModelError, match="server is off"):
        await plan("Add slugify", "context", client, tmp_path)

    assert len(client.requests) == 1


def test_prompts_for_different_jobs_start_the_same() -> None:
    one, two = build_messages("context", "job one"), build_messages("context", "job two")

    assert one[0] == two[0]
    assert "context" in one[0]["content"]
    assert (one[1]["content"], two[1]["content"]) == ("job one", "job two")


# Code and its tests in one job

LINT = LintCheck(type="lint")


def job(id_: str, specialist: str, file: str, *needs: str, check: Check = LINT) -> Task:
    return Task(
        id=id_,
        specialist=specialist,
        title=f"Write {file}",
        files=[file],
        depends_on=list(needs),
        check=check,
    )


def pytest_job(id_: str, file: str, *needs: str) -> Task:
    return job(id_, "tests", file, *needs, check=PytestCheck(type="pytest", path=file))


def merged(*tasks: Task) -> list[Task]:
    return merge_tests_into_code(TaskGraph(goal="x", tasks=list(tasks))).tasks


def test_a_tests_job_joins_the_code_it_tests(tmp_path: Path) -> None:
    tasks = merged(
        job("code", "python", "a.py"),
        pytest_job("tests", "tests/test_a.py", "code"),
        job("docs", "docs", "README.md", "tests", "code"),
    )

    assert [task.id for task in tasks] == ["code", "docs"]
    assert tasks[0].files == ["a.py", "tests/test_a.py"]
    assert tasks[0].check == PytestCheck(type="pytest", path="tests/test_a.py")
    assert "Write a.py" in tasks[0].title
    assert "Write tests/test_a.py" in tasks[0].title
    assert tasks[1].depends_on == ["code"]
    assert validate(TaskGraph(goal="x", tasks=tasks), tmp_path) == []


def test_other_tests_jobs_stay_separate() -> None:
    checked = PytestCheck(type="pytest", path="tests/test_old.py")
    graphs = [
        (job("a", "python", "a.py"), job("b", "python", "b.py"), pytest_job("t", "t.py", "a", "b")),
        (job("a", "python", "a.py", check=checked), pytest_job("t", "t.py", "a")),
        (job("a", "html", "a.html"), pytest_job("t", "t.py", "a")),
        (pytest_job("t", "t.py"),),
        (job("a", "python", "a.py"), job("b", "python", "b.py"), pytest_job("t", "t.py")),
    ]

    for tasks in graphs:
        assert merged(*tasks) == list(tasks)


def test_two_tests_jobs_for_the_same_code_are_not_both_merged() -> None:
    tasks = merged(
        job("code", "python", "a.py"),
        pytest_job("one", "tests/test_one.py", "code"),
        pytest_job("two", "tests/test_two.py", "code"),
    )

    assert [task.id for task in tasks] == ["code", "two"]


def test_a_tests_job_without_a_link_joins_the_only_code_job() -> None:
    tasks = merged(job("code", "python", "a.py"), pytest_job("tests", "tests/test_a.py"))

    assert [task.id for task in tasks] == ["code"]
    assert tasks[0].files == ["a.py", "tests/test_a.py"]
