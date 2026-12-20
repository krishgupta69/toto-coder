"""Day 6: specialist profiles, the PR agent and the mistakes log, alone and inside whole runs."""

import json
from pathlib import Path

import pytest
from test_run import APPROVED, FAILED, change_x, create, do_run, git, plan, task

from toto import mistakes
from toto.graph import SPECIALISTS, Task
from toto.models.client import FakeModelClient
from toto.review import Issue, as_text, review_job
from toto.sandbox import CheckResult
from toto.specialists import ProfileError, best_fit, parse_profile, profiles
from toto.worker import JobInput, _prompt, _temperature

ON = {"specialists": True, "review": True, "mistakes": True}


def verdict(*issues: tuple[str, str]) -> str:
    found = [
        {"file": file, "line": 1, "problem": problem, "fix": "Do it right."}
        for file, problem in issues
    ]
    return json.dumps({"approve": not found, "issues": found})


# Specialist profiles


def test_there_is_a_profile_for_every_specialist_the_planner_can_pick() -> None:
    assert sorted(profiles()) == sorted(SPECIALISTS)
    for profile in profiles().values():
        assert "Example" in profile.prompt and "```" in profile.prompt
        assert profile.extensions and 0 <= profile.temperature <= 1


def test_a_broken_profile_is_reported() -> None:
    with pytest.raises(ProfileError):
        parse_profile("x", "no settings here")
    with pytest.raises(ProfileError):
        parse_profile("x", "+++\ntemperature = 2\nextensions = ['.py']\n+++\nText")


def test_files_decide_the_specialist_only_when_one_clearly_fits() -> None:
    assert best_fit(["index.html"]) == "html"
    assert best_fit(["app.py", "tests/test_app.py"]) == "python"
    assert best_fit(["index.html", "style.css"]) is None  # a tie
    assert best_fit(["logo.png"]) is None


def test_a_worker_uses_the_profile_only_when_asked() -> None:
    job = Task(id="t1", specialist="css", title="Style it", files=["a.css"], depends_on=[])
    plain = JobInput(job, "make it nice", {"a.css": None})
    profiled = JobInput(job, "make it nice", {"a.css": None}, profile=True, attempt=2)

    assert profiles()["css"].prompt not in _prompt(plain)
    assert profiles()["css"].prompt in _prompt(profiled)
    assert _temperature(profiled) == pytest.approx(0.5)


def test_past_mistakes_and_review_requests_reach_the_prompt() -> None:
    job = Task(id="t1", specialist="python", title="Add it", files=["a.py"], depends_on=[])
    text = _prompt(
        JobInput(job, "add", {"a.py": "x = 1\n"}, review="- a.py: wrong", past_mistakes=("m1",))
    )

    assert "Don't make them again:\n- m1" in text
    assert "asks for this:\n- a.py: wrong" in text
    assert "how you will fix it" in text


# The mistakes log


def test_mistakes_match_by_specialist_files_and_words(tmp_path: Path) -> None:
    def mistake(specialist: str, pattern: str, files: list[str]) -> mistakes.Mistake:
        return mistakes.Mistake(
            specialist=specialist, pattern=pattern, bad="-", fix="+fixed", run="r1", files=files
        )

    mistakes.record(tmp_path, mistake("python", "slugify kept the dashes", ["slug.py"]))
    mistakes.record(tmp_path, mistake("python", "unrelated thing", ["other.py"]))
    mistakes.record(tmp_path, mistake("css", "slugify colours", ["slug.py"]))
    (tmp_path / mistakes.FILE_NAME).open("a", encoding="utf-8").write("not json\n")

    found = mistakes.matching(tmp_path, "python", "Make slugify better", ["slug.py"])

    assert [m.pattern for m in found] == ["slugify kept the dashes"]
    assert mistakes.describe(found[0]) == "slugify kept the dashes Fixed by: fixed"


async def test_a_fixed_failure_is_remembered_and_used_next_time(
    repo: Path,
    checks: list[CheckResult],
) -> None:
    checks += [FAILED]
    first, _, _ = await do_run(
        repo,
        [plan(task("t1", "app.py")), APPROVED],
        [change_x(1, 5), change_x(1, 2)],
        features={"mistakes": True},
    )
    second, _, worker = await do_run(
        repo,
        [plan(task("t1", "app.py")), APPROVED],
        [change_x(1, 3)],
        features={"mistakes": True},
    )

    logged = mistakes.load(repo / ".toto")
    assert first.passed and second.passed
    assert len(logged) == 1 and logged[0].pattern.startswith("The check failed")
    assert "Don't make them again" in worker.requests[0].messages[1]["content"]


# The PR agent


async def test_a_review_answer_that_approves_has_no_issues() -> None:
    reply = json.dumps({"approve": True, "issues": [{"file": "a", "problem": "p", "fix": "f"}]})

    result = await review_job(FakeModelClient([reply]), "", "req", "job", "diff")

    assert result is not None and result.approve and result.issues == []


async def test_an_unusable_review_is_skipped() -> None:
    assert await review_job(FakeModelClient(["not json"] * 2), "", "req", "job", "diff") is None


def test_issues_read_as_a_list_a_worker_can_act_on() -> None:
    issues = [Issue(file="a.py", line=3, problem="Off by one.", fix="Use <=.")]

    assert as_text(issues) == "- a.py line 3: Off by one. Fix: Use <=."


async def test_a_job_is_changed_once_when_the_reviewer_asks(
    repo: Path,
    checks: list[CheckResult],
) -> None:
    report, planner, worker = await do_run(
        repo,
        [plan(task("t1", "app.py")), verdict(("app.py", "x must be 3")), verdict()],
        [change_x(1, 2), change_x(2, 3)],
        features={"review": True},
    )

    assert report.passed
    assert report.branch is not None
    assert git(repo, "show", f"{report.branch}:app.py") == "x = 3"
    assert [a.review_fix for a in report.jobs[0].attempts] == [False, True]
    assert "x must be 3" in worker.requests[1].messages[1]["content"]
    assert "Changed as the reviewer asked" in report.jobs[0].note
    assert report.approved is True


async def test_a_review_change_that_fails_its_check_is_left_out(
    repo: Path,
    checks: list[CheckResult],
) -> None:
    checks += [CheckResult(passed=True, exit_code=0, output="", seconds=0), FAILED]
    report, _, _ = await do_run(
        repo,
        [plan(task("t1", "app.py")), verdict(("app.py", "wrong")), verdict()],
        [change_x(1, 2), change_x(2, 9)],
        features={"review": True},
    )

    assert report.passed
    assert "left out" in report.jobs[0].note


async def test_problems_in_the_whole_change_become_fix_jobs(
    repo: Path,
    checks: list[CheckResult],
) -> None:
    report, _, worker = await do_run(
        repo,
        [
            plan(task("t1", "app.py"), task("t2", "new.py")),
            verdict(),
            verdict(),
            verdict(("new.py", "y is missing"), ("elsewhere.py", "not ours")),
        ],
        [change_x(1, 2), create("new.py", "a = 1"), "```python\na = 1\ny = 2\n```"],
        features={"review": True},
    )

    assert report.passed
    assert [job.task.id for job in report.jobs] == ["t1", "t2", "fix1"]
    assert report.jobs[2].task.files == ["new.py"]
    assert "y is missing" in worker.requests[2].messages[1]["content"]
    assert any("elsewhere.py" in note for note in report.review_notes)


async def test_a_job_planned_for_the_wrong_specialist_goes_to_the_right_one(
    repo: Path,
    checks: list[CheckResult],
) -> None:
    page = task("t1", "index.html")  # planned for python
    report, _, worker = await do_run(
        repo,
        [plan(page), APPROVED],
        ["```html\n<p>Hi</p>\n```"],
        features={"specialists": True},
    )

    assert report.jobs[0].task.specialist == "html"
    assert "suit html" in report.jobs[0].note
    assert profiles()["html"].prompt in worker.requests[0].messages[1]["content"]
