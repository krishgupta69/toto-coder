"""Run a job graph: the right order, several jobs at once, never two on the same file.

One coroutine makes every decision. Jobs run as separate asyncio tasks, but only `Scheduler.run`
reads and changes the state, between waits, so there is nothing to race for and no locks to leak.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from toto.graph import Task, TaskGraph, file_key, validate_structure

logger = logging.getLogger(__name__)

EventKind = Literal["started", "finished", "failed", "skipped"]
Outcome = Literal["finished", "failed", "skipped"]


@dataclass(frozen=True)
class Event:
    """Something that happened to a job. `reason` says why it failed or was skipped."""

    kind: EventKind
    task: Task
    reason: str = ""


class JobFailed(Exception):
    """Raise this in `run_job` when a job can't be done. The message says why."""


class Scheduler:
    """Runs each job in `graph` once by calling `run_job`.

    A job succeeds when `run_job` returns and fails for good when it raises. `JobFailed` is the
    expected way to fail. Anything else also fails only that job, but is logged as a bug. Retries
    belong inside `run_job`, so the files stay locked between attempts.
    """

    def __init__(
        self,
        graph: TaskGraph,
        run_job: Callable[[Task], Awaitable[object]],
        max_parallel: int,
        on_event: Callable[[Event], None] = lambda event: None,
    ) -> None:
        if max_parallel < 1:
            raise ValueError("max_parallel must be at least 1")
        errors = validate_structure(graph)
        if errors:  # a missing or circular dependency would leave jobs waiting forever
            raise ValueError("Can't schedule this graph: " + " ".join(errors))
        self._tasks = {task.id: task for task in graph.tasks}
        self._run_job = run_job
        self._max_parallel = max_parallel
        self._on_event = on_event

    async def run(self) -> dict[str, Outcome]:
        """Run every job that can run. Returns how each one ended, in graph order."""
        outcomes: dict[str, Outcome] = {}
        running: dict[str, asyncio.Task[object]] = {}
        try:
            while True:
                self._start_ready_jobs(outcomes, running)
                if not running:
                    return {id_: outcomes[id_] for id_ in self._tasks}
                await asyncio.wait(running.values(), return_when=asyncio.FIRST_COMPLETED)
                # Several jobs can end together, so go through them in graph order.
                for id_ in [id_ for id_ in self._tasks if id_ in running and running[id_].done()]:
                    self._record(id_, running.pop(id_), outcomes)
        finally:
            # Only reached with jobs still running if this run was cancelled or a callback failed.
            for job in running.values():
                job.cancel()
            await asyncio.gather(*running.values(), return_exceptions=True)

    def _start_ready_jobs(
        self, outcomes: dict[str, Outcome], running: dict[str, asyncio.Task[object]]
    ) -> None:
        locked = {file_key(file) for id_ in running for file in self._tasks[id_].files}
        for id_, task in self._tasks.items():
            if len(running) >= self._max_parallel:
                return
            if id_ in outcomes or id_ in running:
                continue
            files = {file_key(file) for file in task.files}
            needs_done = all(outcomes.get(needed) == "finished" for needed in task.depends_on)
            if needs_done and not files & locked:
                locked |= files
                running[id_] = asyncio.create_task(self._call(task))
                self._on_event(Event("started", task))

    async def _call(self, task: Task) -> object:
        return await self._run_job(task)

    def _record(self, id_: str, job: asyncio.Task[object], outcomes: dict[str, Outcome]) -> None:
        task = self._tasks[id_]
        error = asyncio.CancelledError("cancelled") if job.cancelled() else job.exception()
        if error is None:
            outcomes[id_] = "finished"
            self._on_event(Event("finished", task))
            return
        if not isinstance(error, JobFailed):
            logger.error("Job %s stopped because of an unexpected error", id_, exc_info=error)
        outcomes[id_] = "failed"
        self._on_event(Event("failed", task, str(error) or type(error).__name__))
        self._skip_dependents(id_, outcomes)

    def _skip_dependents(self, failed: str, outcomes: dict[str, Outcome]) -> None:
        """Skip every job that needs `failed`, directly or through another job."""
        blocked = {failed}
        changed = True
        while changed:
            changed = False
            for id_, task in self._tasks.items():
                if id_ not in blocked and blocked.intersection(task.depends_on):
                    blocked.add(id_)
                    changed = True
        for id_, task in self._tasks.items():
            if id_ in blocked and id_ not in outcomes:
                outcomes[id_] = "skipped"
                self._on_event(Event("skipped", task, f"it needs '{failed}', which failed"))
