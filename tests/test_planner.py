"""The planner with scripted replies."""

from pathlib import Path

import pytest

from toto.graph import LintCheck, Task, TaskGraph
from toto.models.client import FakeModelClient, ModelError
from toto.planner import PlanError, plan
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
