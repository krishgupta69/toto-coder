"""The benchmark, with scripted models and a fake sandbox."""

import contextlib
import json
import socket
from pathlib import Path
from typing import Any

import pytest

from toto import bench, hardware
from toto import devices as devices_module
from toto import run as run_module
from toto.bench import SleepWatch
from toto.config import FeatureSettings, TotoConfig
from toto.graph import Check, LintCheck, PytestCheck, Task, TaskGraph
from toto.models.client import FakeModelClient
from toto.planner import as_one_job
from toto.report import Attempt, JobReport, RunReport
from toto.sandbox import CheckResult

APPROVED = json.dumps({"approve": True, "summary": "Fine.", "fixes": []})
PLAN = json.dumps(
    {
        "goal": "x",
        "tasks": [
            {
                "id": "a",
                "specialist": "python",
                "title": "A",
                "files": ["a.py"],
                "depends_on": [],
                "check": {"type": "lint"},
            },
            {
                "id": "b",
                "specialist": "python",
                "title": "B",
                "files": ["b.py"],
                "depends_on": [],
                "check": {"type": "lint"},
            },
        ],
    }
)


@pytest.fixture
def tasks(tmp_path: Path) -> Path:
    for name, kind in (("one", "feature"), ("two", "bug fix")):
        folder = tmp_path / "tasks" / name
        (folder / "repo").mkdir(parents=True)
        (folder / "repo" / "readme.txt").write_text("hi\n", encoding="utf-8")
        (folder / "hidden_tests").mkdir()
        (folder / "request.txt").write_text(f"Do {name}\n", encoding="utf-8")
        (folder / "task.toml").write_text(f'kind = "{kind}"\n', encoding="utf-8")
    return tmp_path / "tasks"


def test_tasks_are_read_with_their_kind(tasks: Path) -> None:
    loaded = bench.load_tasks(tasks)

    assert [(task.name, task.kind, task.request) for task in loaded] == [
        ("one", "feature", "Do one"),
        ("two", "bug fix", "Do two"),
    ]
    assert [task.name for task in bench.load_tasks(tasks, ["two"])] == ["two"]
    with pytest.raises(ValueError, match="No such tasks: nope"):
        bench.load_tasks(tasks, ["nope"])


def test_every_real_task_has_a_kind() -> None:
    loaded = bench.load_tasks(Path(__file__).parent.parent / "benchmarks" / "tasks")

    assert len(loaded) >= 10
    assert all(task.kind != "other" for task in loaded)
    assert {task.kind for task in loaded} >= {"feature", "bug fix", "refactor", "web page"}


def test_the_baseline_is_the_whole_plan_as_one_job() -> None:
    def task(id_: str, file: str, check: Check) -> Task:
        return Task(
            id=id_, specialist="python", title=id_, files=[file], depends_on=[], check=check
        )

    graph = TaskGraph(
        goal="x",
        tasks=[
            task("a", "a.py", PytestCheck(type="pytest", path="tests/test_a.py")),
            task("b", "B.py", PytestCheck(type="pytest", path="tests/test_b.py")),
            task("c", "b.py", LintCheck(type="lint")),
        ],
    )

    (job,) = as_one_job(graph).tasks

    assert job.files == ["a.py", "b.py"]
    assert job.depends_on == []
    assert job.check is not None
    assert job.check.model_dump() == {
        "type": "command",
        "run": "python -m pytest -q -p no:cacheprovider ./tests/test_a.py ./tests/test_b.py",
    }


async def test_a_benchmark_runs_both_modes_and_measures_them(
    tasks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    planners: list[FakeModelClient] = []

    async def fake_run(request: str, repo: Path, config: TotoConfig, **options: Any) -> Any:
        replies = [PLAN, "a = 1", "b = 2"] + ([] if options["single_job"] else [APPROVED])
        if options["single_job"]:
            replies[1:3] = ["a.py\n```\na = 1\n```\nb.py\n```\nb = 2\n```"]
        planner = FakeModelClient(replies)
        planners.append(planner)
        return await run_module.run(
            request, repo, config, planner=planner, worker=planner, **options
        )

    async def fake_check(*args: Any) -> CheckResult:
        return CheckResult(passed=True, exit_code=0, output="", seconds=0)

    async def hidden(folder: Path, task: str, *args: Any) -> bool:
        return task == "one"

    monkeypatch.setattr(bench, "run", fake_run)
    monkeypatch.setattr(devices_module, "run_check", fake_check)
    monkeypatch.setattr(run_module, "ensure_ready", lambda mode: None)
    monkeypatch.setattr(bench, "run_hidden_tests", hidden)
    lines: list[str] = []

    record = await bench.bench(TotoConfig(), tasks, bench.load_tasks(tasks), 2, lines.append)

    assert [(r.task, r.mode, r.repeat) for r in record.results] == [
        ("one", "baseline", 1),
        ("one", "toto", 1),
        ("two", "baseline", 1),
        ("two", "toto", 1),
        ("one", "toto", 2),
        ("one", "baseline", 2),
        ("two", "toto", 2),
        ("two", "baseline", 2),
    ]
    jobs = {r.mode: r.jobs for r in record.results}
    assert jobs == {"baseline": 1, "toto": 2}
    assert all(r.toto_passed and r.cloud_calls == 0 for r in record.results)
    assert [r.passed for r in record.results[:4]] == [True, True, False, False]
    assert all(r.tokens_by_device["this computer"] > 0 for r in record.results)
    assert "one (baseline, run 1 of 2)..." in lines

    text = bench.render_results(record)
    assert "| Hidden tests passed | 2/4 (50%) | 2/4 (50%) |" in text
    assert "| one | feature | 2/2 (100%) | 2/2 (100%) |" in text
    assert "TOTO and the baseline passed the same number of runs, out of 4 each." in text
    assert "No run connected to anything outside" in text


def test_connections_outside_this_network_are_counted() -> None:
    with bench.count_cloud_calls() as calls:
        with socket.socket() as local:
            local.settimeout(0.2)
            with contextlib.suppress(OSError):
                local.connect(("127.0.0.1", 9))
        bench._on_audit_event("socket.connect", (None, ("192.168.1.20", 8080)))
        bench._on_audit_event("socket.connect", (None, ("140.82.112.3", 443)))

    assert calls == ["140.82.112.3"]


def test_the_findings_say_who_won_and_admit_losses() -> None:
    def result(mode: bench.Mode, task: str, passed: bool, seconds: float) -> bench.Result:
        return bench.Result(
            task=task,
            mode=mode,
            repeat=1,
            passed=passed,
            toto_passed=passed,
            seconds=seconds,
            tokens_in=1,
            tokens_out=1,
            tokens_by_device={},
            jobs=1,
            attempts=1,
            cloud_calls=0,
            gpu_wh=None,
            cpu_wh=None,
        )

    findings = bench._findings(
        {
            "baseline": [result("baseline", "a", True, 10), result("baseline", "b", True, 10)],
            "toto": [result("toto", "a", True, 30), result("toto", "b", False, 30)],
        }
    )

    assert findings[0] == "- The baseline passed 1 more runs than TOTO, out of 2 each."
    assert findings[1] == "- TOTO's median run took 3.0 times as long as the baseline's."
    assert "- Only the baseline ever passed: b." in findings


def test_energy_is_left_out_when_it_cannot_be_measured() -> None:
    assert bench._energy([None, None]) == "n/a"
    assert bench._energy([1.0, None]) == "n/a"
    assert bench._energy([1.0, 2.0]) == "1.50 Wh"


def test_tasks_used_while_developing_prompts_are_counted_apart() -> None:
    def result(mode: bench.Mode, task: str, passed: bool) -> bench.Result:
        return bench.Result(
            task=task,
            mode=mode,
            repeat=1,
            passed=passed,
            toto_passed=passed,
            seconds=10,
            tokens_in=1,
            tokens_out=1,
            tokens_by_device={},
            jobs=1,
            attempts=1,
            cloud_calls=0,
            gpu_wh=None,
            cpu_wh=None,
        )

    record = bench.Record(
        date="2026-12-21",
        toto_version="0",
        commit="abc",
        hardware=hardware.scan(),
        models={},
        ollama_version=None,
        sandbox="docker",
        repeat=1,
        tasks=[
            bench.Task(name="old", kind="feature", request="x", used_in_development=True),
            bench.Task(name="new", kind="feature", request="y"),
        ],
        results=[
            result("baseline", "old", False),
            result("toto", "old", True),
            result("baseline", "new", True),
            result("toto", "new", False),
        ],
    )

    text = bench.render_results(record)

    assert "| Hidden tests passed | 1/2 (50%) | 1/2 (50%) |" in text
    assert "| Passed, unseen tasks only | 1/1 (100%) | 0/1 (0%) |" in text
    assert "| old * | feature |" in text
    assert (
        "On the 1 tasks not used while developing the prompts, the baseline passed 1 of 1" in text
    )


PLAN_TASK = {
    "id": "t1",
    "specialist": "python",
    "title": "Do it",
    "files": ["a.py"],
    "depends_on": [],
    "check": {"type": "lint"},
}


def test_tokens_are_counted_for_the_device_that_used_them() -> None:
    report = RunReport(
        id="r", request="x", branch=None, planner_tokens_in=100, planner_tokens_out=50
    )
    job = JobReport(task=Task.model_validate(PLAN_TASK))
    job.attempts = [
        Attempt(tokens_in=10, tokens_out=5, device="phone"),
        Attempt(tokens_in=20, tokens_out=5),
    ]
    report.jobs = [job]

    assert bench._tokens_by_device(report) == {"this computer": 175, "phone": 15}


async def test_each_toto_variant_runs_with_its_own_features(
    tasks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[bool, FeatureSettings]] = []

    async def fake_run(request: str, repo: Path, config: TotoConfig, **options: Any) -> Any:
        seen.append((options["single_job"], config.features))
        return RunReport(id="r", request=request, branch=None)

    monkeypatch.setattr(bench, "run", fake_run)
    variants = bench.feature_variants(FeatureSettings(mistakes=True))

    record = await bench.bench(
        TotoConfig(), tasks, bench.load_tasks(tasks, ["one"]), 1, variants=variants
    )

    assert record.modes == [
        "baseline",
        "toto",
        "toto+review",
        "toto+specialists",
        "toto+specialists+review",
    ]
    assert seen[0] == (True, FeatureSettings())  # the baseline never gets features
    assert seen[4][1] == FeatureSettings(specialists=True, review=True, mistakes=True)
    text = bench.render_results(record)
    assert "| | Baseline | TOTO | TOTO + review | TOTO + specialists |" in text
    assert "- TOTO + specialists: with specialists, mistakes" in text
    assert "- TOTO + review passed 0 of 1 runs, against 0 for plain TOTO." in text


class PowerCut(Exception):
    pass


def _runs_until(stop_at: int | None, calls: list[str]) -> Any:
    """A `run` that does nothing, and fails like a power cut on call number `stop_at`."""

    async def fake_run(request: str, repo: Path, config: TotoConfig, **options: Any) -> Any:
        calls.append(request)
        if len(calls) == stop_at:
            raise PowerCut
        return RunReport(id="r", request=request, branch=None)

    return fake_run


async def test_every_finished_run_is_saved_so_a_stopped_benchmark_carries_on(
    tasks: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep = tmp_path / "bench" / bench.UNFINISHED
    loaded = bench.load_tasks(tasks)
    calls: list[str] = []
    monkeypatch.setattr(bench, "run", _runs_until(3, calls))

    with pytest.raises(PowerCut):
        await bench.bench(TotoConfig(), tasks, loaded, 1, keep=keep)

    saved = bench.Record.model_validate_json(keep.read_text(encoding="utf-8"))
    assert [(r.task, r.mode) for r in saved.results] == [("one", "baseline"), ("one", "toto")]

    calls.clear()
    monkeypatch.setattr(bench, "run", _runs_until(None, calls))
    lines: list[str] = []
    record = await bench.bench(TotoConfig(), tasks, loaded, 1, lines.append, keep=keep, resume=True)

    assert calls == ["Do two", "Do two"]  # only the runs that hadn't finished
    assert [(r.task, r.mode) for r in record.results] == [
        ("one", "baseline"),
        ("one", "toto"),
        ("two", "baseline"),
        ("two", "toto"),
    ]
    assert lines[0] == "Carrying on: 2 of 4 runs were already done."
    assert record.stops == 1
    assert "- Stopped and carried on with `--resume` once;" in bench.render_results(record)


async def test_starting_again_never_overwrites_an_unfinished_benchmark(
    tasks: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep = tmp_path / bench.UNFINISHED
    keep.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(bench, "run", _runs_until(None, []))

    with pytest.raises(bench.BenchError, match="Carry it on with --resume"):
        await bench.bench(TotoConfig(), tasks, bench.load_tasks(tasks), 1, keep=keep)

    assert keep.read_text(encoding="utf-8") == "{}"


async def test_a_benchmark_measured_differently_is_not_carried_on(
    tasks: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep = tmp_path / bench.UNFINISHED
    loaded = bench.load_tasks(tasks, ["one"])
    calls: list[str] = []
    monkeypatch.setattr(bench, "run", _runs_until(2, calls))
    with pytest.raises(PowerCut):
        await bench.bench(TotoConfig(), tasks, loaded, 2, keep=keep)

    with pytest.raises(bench.BenchError, match="different repeat"):
        await bench.bench(TotoConfig(), tasks, loaded, 1, keep=keep, resume=True)
    with pytest.raises(bench.BenchError, match="no unfinished benchmark"):
        await bench.bench(TotoConfig(), tasks, loaded, 2, keep=tmp_path / "nope", resume=True)
    keep.write_text("not json", encoding="utf-8")
    with pytest.raises(bench.BenchError, match="can't be read"):
        await bench.bench(TotoConfig(), tasks, loaded, 2, keep=keep, resume=True)


async def test_a_run_is_measured_again_when_the_computer_slept(
    tasks: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [0.0]
    calls: list[str] = []

    async def fake_run(request: str, repo: Path, config: TotoConfig, **options: Any) -> Any:
        calls.append(repo.name)
        if len(calls) == 1:
            now[0] += 3 * 3600  # the lid was closed for three hours
        return RunReport(id="r", request=request, branch=None)

    monkeypatch.setattr(bench, "run", fake_run)
    monkeypatch.setattr(bench, "SleepWatch", lambda: SleepWatch(clock=lambda: now[0]))
    lines: list[str] = []

    record = await bench.bench(
        TotoConfig(), tasks, bench.load_tasks(tasks, ["one"]), 1, lines.append
    )

    assert calls == ["one-baseline-1", "one-baseline-1-2", "one-toto-1"]
    assert [(r.task, r.mode) for r in record.results] == [("one", "baseline"), ("one", "toto")]
    assert "  The computer slept for 180 minutes, so this run is measured again" in lines
