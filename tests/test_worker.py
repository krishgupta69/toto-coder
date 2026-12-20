"""The worker with scripted replies."""

import pytest

from toto.graph import LintCheck, PytestCheck, Task
from toto.models.client import FakeModelClient, ModelOutputError
from toto.worker import JobInput, run_job

GOOD = "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
TASK = Task(
    id="t1",
    specialist="python",
    title="Set x to 2",
    files=["app.py", "new.py"],
    depends_on=[],
    check=PytestCheck(type="pytest", path="tests/test_x.py"),
)


def job(**changes: object) -> JobInput:
    fields = {"task": TASK, "request": "Make x two", "files": {"app.py": "x = 1\n", "new.py": None}}
    return JobInput(**(fields | changes))


async def test_a_good_diff_is_returned_clean() -> None:
    client = FakeModelClient([f"Sure!\n```diff\n{GOOD}```"])

    result = await run_job(job(), "the repo context", client)

    assert (result.diff, result.error) == (GOOD.replace("-1 +1", "-1,1 +1,1"), None)
    assert result.tokens_out > 0


async def test_the_prompt_has_what_the_job_needs_and_nothing_else() -> None:
    client = FakeModelClient([GOOD])

    await run_job(job(earlier=["+def helper(): ..."]), "the repo context", client)

    system, user = client.requests[0].messages
    assert system["content"].endswith("the repo context")
    for text in (
        "Make x two",
        "Set x to 2",
        "only change these files: app.py, new.py",
        "app.py now:\n```\nx = 1\n```",
        "new.py doesn't exist yet",
        "+def helper(): ...",
        "pytest on tests/test_x.py",
    ):
        assert text in user["content"]
    assert "didn't work" not in user["content"]


async def test_feedback_from_the_last_attempt_is_included() -> None:
    client = FakeModelClient([GOOD])

    await run_job(job(feedback="The tests failed: 1 != 2"), "context", client)

    assert "The tests failed: 1 != 2" in client.requests[0].messages[1]["content"]


async def test_a_diff_for_another_file_is_retried_with_the_reason() -> None:
    client = FakeModelClient([GOOD.replace("app.py", "secrets.py"), GOOD])

    result = await run_job(job(), "context", client)

    assert result.diff is not None
    assert result.error is None
    retry = client.requests[1].messages
    assert [message["role"] for message in retry] == ["system", "user", "assistant", "user"]
    assert "may only change: app.py, new.py" in retry[3]["content"]


async def test_a_cut_off_reply_is_retried() -> None:
    client = FakeModelClient([ModelOutputError("cut off at max_tokens=4096"), GOOD])

    result = await run_job(job(), "context", client)

    assert result.diff is not None
    assert "cut off" in client.requests[1].messages[1]["content"]


async def test_two_unusable_answers_return_the_reason_and_the_cost() -> None:
    client = FakeModelClient(["no idea", "still no idea"])

    result = await run_job(job(), "context", client)

    assert result.diff is None
    assert "which file each code block is for" in (result.error or "")
    assert result.tokens_in > 0
    assert len(client.requests) == 2


async def test_files_with_code_blocks_are_fenced_safely() -> None:
    task = TASK.model_copy(update={"files": ["README.md"], "check": LintCheck(type="lint")})
    client = FakeModelClient(["--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-# Hi\n+# Hello\n"])

    await run_job(job(task=task, files={"README.md": "# Hi\n```\ncode\n```\n"}), "c", client)

    assert "````\n# Hi\n```\ncode\n```\n````" in client.requests[0].messages[1]["content"]


# Whole files instead of diffs


def one_file(file: str, text: str | None) -> JobInput:
    return job(task=TASK.model_copy(update={"files": [file]}), files={file: text})


async def ask(job_input: JobInput, *replies: str) -> tuple[str | None, str | None]:
    result = await run_job(job_input, "context", FakeModelClient(replies))
    return result.diff, result.error


@pytest.mark.parametrize(
    "reply",
    [
        "```python\nx = 2\n```",
        "Here is the file:\n\n```\nx = 2\n```\nI changed x.",
        "```python\nx = 2\n",
        "x = 2\n",
    ],
    ids=["code block", "with chatter", "block never closed", "no block at all"],
)
async def test_a_whole_file_becomes_a_diff(reply: str) -> None:
    diff, error = await ask(one_file("app.py", "x = 1\n"), reply)

    assert error is None
    assert diff == "--- a/app.py\n+++ b/app.py\n@@ -1,1 +1,1 @@\n-x = 1\n+x = 2\n"


@pytest.mark.parametrize(
    "reply",
    [
        "`app.py`:\n```python\nx = 2\n```\n\n### new.py\n```python\ny = 3\n```\n",
        "```python\n# app.py\nx = 2\n```\n\n```python\n# new.py\ny = 3\n```\n",
        "```\napp.py\n```python\nx = 2\n```\n\n```\nnew.py\n```python\ny = 3\n```\n",
        "```python app.py\nx = 2\n```\n```python new.py\ny = 3\n```\n",
    ],
    ids=["line before", "comment inside", "block of its own", "after the marks"],
)
async def test_whole_files_for_a_job_with_several(reply: str) -> None:
    diff, error = await ask(job(), reply)

    assert error is None
    assert diff == (
        "--- a/app.py\n+++ b/app.py\n@@ -1,1 +1,1 @@\n-x = 1\n+x = 2\n"
        "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,1 @@\n+y = 3\n"
    )


async def test_files_with_similar_names_are_not_mixed_up() -> None:
    files = {"app.py": "a = 1\n", "web/app.py": "b = 1\n"}
    task = TASK.model_copy(update={"files": list(files)})
    reply = "web/app.py\n```\nb = 2\n```\napp.py\n```\na = 2\n```\n"

    diff, _ = await ask(job(task=task, files=files), reply)

    assert diff is not None
    assert "+++ b/web/app.py\n@@ -1,1 +1,1 @@\n-b = 1\n+b = 2\n" in diff
    assert "+++ b/app.py\n@@ -1,1 +1,1 @@\n-a = 1\n+a = 2\n" in diff


@pytest.mark.parametrize("around", ["```markdown\n{}\n```", "Here:\n```\n{}\n```\n", "{}"])
async def test_a_markdown_file_keeps_its_own_code_blocks(around: str) -> None:
    reply = around.format("# Hi\n\n```python\nx = 1\n```\n\nBye")

    diff, _ = await ask(one_file("README.md", None), reply)

    assert diff is not None
    assert [line[1:] for line in diff.split("\n")[3:-1]] == [
        "# Hi",
        "",
        "```python",
        "x = 1",
        "```",
        "",
        "Bye",
    ]


@pytest.mark.parametrize(
    ("reply", "problem"),
    [
        ("```\nx = 1\n```", "same as the current file"),
        ("```\n```", "empty"),
        ("```\ny = 1\n# ... rest of the code ...\n```", "placeholder comment"),
    ],
)
async def test_useless_whole_files_are_refused(reply: str, problem: str) -> None:
    diff, error = await ask(one_file("app.py", "x = 1\n"), reply, reply)

    assert diff is None
    assert problem in (error or "")


async def test_big_files_are_changed_with_diffs() -> None:
    big = "x = 1\n" * 5000
    client = FakeModelClient(["--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"])

    await run_job(one_file("app.py", big), "context", client)
    small_client = FakeModelClient(["x = 2"])
    await run_job(one_file("app.py", "x = 1\n"), "context", small_client)

    assert "unified diff" in client.requests[0].messages[1]["content"]
    assert "complete new content of app.py" in small_client.requests[0].messages[1]["content"]


async def test_the_users_words_are_rules_and_not_background() -> None:
    client = FakeModelClient([GOOD])

    await run_job(job(), "context", client)

    prompt = client.requests[0].messages[1]["content"]
    assert "must follow it exactly:\nMake x two" in prompt
    assert "First list the rules" in prompt


async def test_retries_explain_the_problem_first_and_get_more_freedom() -> None:
    temperatures = []
    for attempt in (1, 2, 3, 4):
        client = FakeModelClient([GOOD])
        await run_job(job(attempt=attempt, feedback="It broke." * (attempt > 1)), "c", client)
        temperatures.append(client.requests[0].temperature)

    assert temperatures == [0.2, 0.5, 0.8, 0.8]
    prompt = client.requests[0].messages[1]["content"]
    assert "First say in one or two sentences what caused the problem" in prompt
    assert "First list the rules" not in prompt
