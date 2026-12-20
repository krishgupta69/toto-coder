"""The worker with scripted replies."""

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
    assert "There is no diff" in (result.error or "")
    assert result.tokens_in > 0
    assert len(client.requests) == 2


async def test_files_with_code_blocks_are_fenced_safely() -> None:
    task = TASK.model_copy(update={"files": ["README.md"], "check": LintCheck(type="lint")})
    client = FakeModelClient(["--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-# Hi\n+# Hello\n"])

    await run_job(job(task=task, files={"README.md": "# Hi\n```\ncode\n```\n"}), "c", client)

    assert "````\n# Hi\n```\ncode\n```\n````" in client.requests[0].messages[1]["content"]
