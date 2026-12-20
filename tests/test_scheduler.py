"""Order, parallelism, file locks and failures, with fake jobs."""

import asyncio
import random
from collections.abc import Awaitable, Callable

import pytest

from toto.graph import LintCheck, Task, TaskGraph, file_key
from toto.scheduler import Event, JobFailed, Outcome, Scheduler


def task(id_: str, *depends_on: str, files: list[str] | None = None) -> Task:
    return Task(
        id=id_,
        specialist="python",
        title=id_,
        files=files or [f"{id_}.py"],
        depends_on=list(depends_on),
        check=LintCheck(type="lint"),
    )


class Recorder:
    """Runs fake jobs and writes down everything that happened."""

    def __init__(self, *tasks: Task, max_parallel: int = 10, failing: str = "") -> None:
        self.log: list[str] = []
        self.reasons: dict[str, str] = {}
        self.most_at_once = 0
        self._running: set[str] = set()
        self._failing = failing.split()
        graph = TaskGraph(goal="test", tasks=list(tasks))
        self.scheduler = Scheduler(graph, self.job, max_parallel, self.on_event)

    async def job(self, task: Task) -> None:
        self._running.add(task.id)
        self.most_at_once = max(self.most_at_once, len(self._running))
        await asyncio.sleep(0)
        self._running.remove(task.id)
        if task.id in self._failing:
            raise JobFailed(f"{task.id} broke")

    def on_event(self, event: Event) -> None:
        self.log.append(f"{event.kind} {event.task.id}")
        if event.reason:
            self.reasons[event.task.id] = event.reason


DIAMOND = (task("a"), task("b", "a"), task("c", "a"), task("d", "b", "c"))


async def test_a_diamond_runs_in_order_with_the_middle_in_parallel() -> None:
    recorder = Recorder(*DIAMOND)

    outcomes = await recorder.scheduler.run()

    assert outcomes == dict.fromkeys("abcd", "finished")
    assert recorder.log == [
        "started a",
        "finished a",
        "started b",
        "started c",
        "finished b",
        "finished c",
        "started d",
        "finished d",
    ]
    assert recorder.most_at_once == 2


async def test_never_more_than_max_parallel() -> None:
    recorder = Recorder(*(task(id_) for id_ in "abcdef"), max_parallel=2)

    await recorder.scheduler.run()

    assert recorder.most_at_once == 2
    assert len(recorder.log) == 12


@pytest.mark.parametrize("other", ["shared.py", "./shared.py", "SHARED.py"])
async def test_jobs_on_the_same_file_never_overlap(other: str) -> None:
    recorder = Recorder(
        task("a", files=["x.py", "shared.py"]), task("b", files=[other, "y.py"]), task("c")
    )

    await recorder.scheduler.run()

    assert recorder.log[:2] == ["started a", "started c"]
    assert recorder.log.index("started b") > recorder.log.index("finished a")


async def test_a_failure_skips_everything_that_needs_it_and_nothing_else() -> None:
    recorder = Recorder(
        task("bad"),
        task("child", "bad"),
        task("grandchild", "child", "fine"),
        task("fine"),
        task("after", "fine"),
        failing="bad",
    )

    outcomes = await recorder.scheduler.run()

    assert outcomes == {
        "bad": "failed",
        "child": "skipped",
        "grandchild": "skipped",
        "fine": "finished",
        "after": "finished",
    }
    assert recorder.reasons == {
        "bad": "bad broke",
        "child": "it needs 'bad', which failed",
        "grandchild": "it needs 'bad', which failed",
    }
    assert "started child" not in recorder.log


async def test_two_failures_skip_a_shared_dependent_once() -> None:
    recorder = Recorder(task("a"), task("b"), task("c", "a", "b"), failing="a b")

    outcomes = await recorder.scheduler.run()

    assert outcomes == {"a": "failed", "b": "failed", "c": "skipped"}
    assert recorder.log.count("skipped c") == 1


async def test_a_failed_job_gives_its_files_back() -> None:
    recorder = Recorder(task("a", files=["x.py"]), task("b", files=["x.py"]), failing="a")

    assert await recorder.scheduler.run() == {"a": "failed", "b": "finished"}


async def test_a_scheduler_can_run_again() -> None:
    recorder = Recorder(*DIAMOND)

    assert await recorder.scheduler.run() == await recorder.scheduler.run()


async def run_with(
    job: Callable[[Task], Awaitable[object]],
    *tasks: Task,
    on_event: Callable[[Event], None] = lambda event: None,
) -> dict[str, Outcome]:
    return await Scheduler(TaskGraph(goal="test", tasks=list(tasks)), job, 5, on_event).run()


async def test_a_job_that_cancels_itself_counts_as_failed() -> None:
    async def job(task: Task) -> None:
        if task.id == "a":
            raise asyncio.CancelledError

    assert await run_with(job, task("a"), task("b")) == {"a": "failed", "b": "finished"}


async def test_a_bug_in_a_job_is_logged_but_a_normal_failure_is_not(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def job(task: Task) -> None:
        raise JobFailed("tests fail") if task.id == "a" else TypeError("a bug")

    outcomes = await run_with(job, task("a"), task("b"))

    assert outcomes == {"a": "failed", "b": "failed"}
    (record,) = caplog.records
    assert "Job b" in record.message
    assert record.exc_info is not None


async def test_cancelling_the_run_stops_its_jobs() -> None:
    stopped = []

    async def job(task: Task) -> None:
        try:
            await asyncio.sleep(60)
        finally:
            stopped.append(task.id)

    run = asyncio.create_task(run_with(job, task("a"), task("b")))
    await asyncio.sleep(0.01)
    run.cancel()

    with pytest.raises(asyncio.CancelledError):
        await run
    assert sorted(stopped) == ["a", "b"]


async def test_a_broken_callback_stops_the_run_and_its_jobs() -> None:
    stopped = []

    async def job(task: Task) -> None:
        try:
            await asyncio.sleep(0 if task.id == "a" else 60)
        finally:
            stopped.append(task.id)

    def on_event(event: Event) -> None:
        if event.kind == "finished":
            raise ValueError("bad callback")

    with pytest.raises(ValueError, match="bad callback"):
        await run_with(job, task("a"), task("b"), on_event=on_event)
    assert stopped == ["a", "b"]


@pytest.mark.parametrize(
    ("tasks", "problem"),
    [
        ([task("a", "b"), task("b", "a")], "in a circle: a, b"),
        ([task("a", "ghost")], "'ghost', which doesn't exist"),
        ([task("a"), task("a")], "used 2 times"),
        ([], "no tasks"),
    ],
)
def test_a_graph_that_could_wait_forever_is_refused(tasks: list[Task], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        Recorder(*tasks)


def test_max_parallel_must_be_positive() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        Recorder(task("a"), max_parallel=0)


@pytest.mark.parametrize("seed", range(30))
async def test_random_graphs_keep_every_promise(seed: int) -> None:
    """Whatever the graph and timing: right order, no shared files, no job lost or run twice."""
    rng = random.Random(seed)
    ids = [f"t{number}" for number in range(rng.randint(1, 15))]
    tasks = [
        task(
            id_,
            *rng.sample(ids[:index], rng.randint(0, min(index, 3))),
            files=rng.sample(["a.py", "b.py", "c.py", "d.py", "A.py"], rng.randint(1, 2)),
        )
        for index, id_ in enumerate(ids)
    ]
    rng.shuffle(tasks)
    failing = {id_ for id_ in ids if rng.random() < 0.15}
    limit = rng.randint(1, 4)
    locked: set[str] = set()
    ended: dict[str, bool] = {}
    active = 0

    async def job(task: Task) -> None:
        nonlocal active
        files = {file_key(file) for file in task.files}
        assert not files & locked, "two jobs had the same file"
        assert all(ended.get(needed) for needed in task.depends_on), "started too early"
        assert task.id not in ended, "ran twice"
        locked.update(files)
        active += 1
        assert active <= limit, "too many at once"
        for _ in range(rng.randint(0, 4)):
            await asyncio.sleep(0)
        active -= 1
        locked.difference_update(files)
        ended[task.id] = task.id not in failing
        if task.id in failing:
            raise JobFailed("planned failure")

    reasons: dict[str, str] = {}

    def on_event(event: Event) -> None:
        if event.reason:
            reasons[event.task.id] = event.reason

    scheduler = Scheduler(TaskGraph(goal="test", tasks=tasks), job, limit, on_event)
    outcomes = await asyncio.wait_for(scheduler.run(), timeout=5)

    by_id = {task.id: task for task in tasks}
    assert set(outcomes) == set(ids)
    for id_, outcome in outcomes.items():
        blocked = any(outcomes[needed] != "finished" for needed in by_id[id_].depends_on)
        expected = "skipped" if blocked else "failed" if id_ in failing else "finished"
        # A broken promise above fails its job, and the reason shows up here.
        assert outcome == expected, reasons.get(id_)
