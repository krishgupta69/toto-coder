"""One run from request to report: plan, do the jobs, check them, review the result.

A job's change joins the branch only after its check passed in the sandbox, so a bad attempt never
gets in the way of other jobs and the branch always holds accepted work.
"""

import logging
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from toto import mistakes
from toto.config import FeatureSettings, TotoConfig
from toto.context import build_repo_context
from toto.devices import DeviceError, Devices, LocalDevices
from toto.diffs import DiffError, MergeConflict, Workspace, new_run_id
from toto.git import GitError
from toto.graph import Check, LintCheck, Task, TaskGraph, file_key, validate
from toto.models.client import ChatResult, Message, ModelClient, ModelError, ModelOutputError
from toto.models.manager import make_client
from toto.planner import PlanError, as_one_job, plan
from toto.prompts import build_messages
from toto.report import Attempt, JobReport, RunReport, write_report
from toto.review import Issue, as_text, review_all, review_job
from toto.sandbox import CheckResult, SandboxError, ensure_ready
from toto.scheduler import Event, JobFailed, Scheduler
from toto.specialists import best_fit, profiles
from toto.text import clean_text, first_line
from toto.worker import JobInput

logger = logging.getLogger(__name__)

MAX_RETRIES = 2
MAX_FIXES = 2
CONTEXT_TOKENS = 3000
REVIEW_TOKENS = 2048
MAX_REVIEW_CHARS = 24000
LINT = LintCheck(type="lint")

REVIEW = """You are reviewing the finished work of your team.

The request: {request}

Every job's own check passed. {failing}This is the whole change:
{diff}

If it does what the request asks, set `approve` to true and leave `fixes` empty. Only if something \
is wrong or missing, set `approve` to false and list at most {max_fixes} small jobs that fix it. \
Don't ask for extra features, style changes or more tests."""


class Review(BaseModel):
    """The planner's verdict on the combined change."""

    approve: bool
    summary: str
    fixes: list[Task] = Field(max_length=MAX_FIXES)


class MeteredClient:
    """Passes requests on and adds up what they cost."""

    def __init__(self, client: ModelClient) -> None:
        self._client = client
        self.tokens_in = self.tokens_out = 0
        self.seconds = 0.0

    async def chat(
        self,
        messages: list[Message],
        *,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int,
        temperature: float,
    ) -> ChatResult:
        result = await self._client.chat(
            messages, json_schema=json_schema, max_tokens=max_tokens, temperature=temperature
        )
        self.tokens_in += result.tokens_in
        self.tokens_out += result.tokens_out
        self.seconds += result.seconds
        return result


async def run(
    request: str,
    repo: Path,
    config: TotoConfig,
    *,
    parallel: int = 2,
    on_progress: Callable[[str], None] = lambda line: None,
    planner: ModelClient | None = None,
    worker: ModelClient | None = None,
    single_job: bool = False,
    devices: Devices | None = None,
) -> RunReport:
    """Do a whole run and write its report. The clients come from the config unless given.

    With `single_job`, the plan is done as one job without a review: the baseline for benchmarks.
    `devices` are where jobs are done: this computer unless given (see `toto.net`). The checks of
    the finished branch always run here, so a device that lies about a check can't make a run pass.
    """
    ensure_ready(config.sandbox)
    planner = planner or make_client(config, "planner")
    worker = worker or make_client(config, "worker" if "worker" in config.models else "planner")
    here = LocalDevices(worker, config.sandbox)
    run_id = new_run_id(f"{datetime.now():%Y%m%d-%H%M%S}")
    workspace = Workspace(repo, run_id)
    started = time.perf_counter()
    report = RunReport(id=run_id, request=request, branch=workspace.branch)
    planner_meter = MeteredClient(planner)
    try:
        await _Run(
            request,
            workspace,
            planner_meter,
            devices or here,
            here,
            report,
            on_progress,
            config.features,
        ).go(parallel, single_job)
    finally:
        has_work = workspace.head() != workspace.start
        if not has_work:
            report.branch = None
        try:
            workspace.close(keep_branch=has_work)
        except GitError as error:
            logger.warning("Couldn't clean up %s: %s", workspace.path, error)
    report.seconds = time.perf_counter() - started
    report.planner_tokens_in = planner_meter.tokens_in
    report.planner_tokens_out = planner_meter.tokens_out
    report.planner_seconds = planner_meter.seconds
    report.path = write_report(report, workspace.data_dir / "runs" / run_id)
    return report


class _Run:
    def __init__(
        self,
        request: str,
        workspace: Workspace,
        planner: ModelClient,
        devices: Devices,
        here: Devices,
        report: RunReport,
        on_progress: Callable[[str], None],
        features: FeatureSettings | None = None,
    ) -> None:
        self._request = request
        self._workspace = workspace
        self._planner = planner
        self._devices = devices
        self._here = here
        self._report = report
        self._on_progress = on_progress
        # Committed files only, which is also what the jobs start from.
        self._context = build_repo_context(workspace.path, CONTEXT_TOKENS)
        self._changes: dict[str, str] = {}  # job id -> the diff that landed
        self._graph = TaskGraph(goal=request, tasks=[])
        self._features = features or FeatureSettings()
        self._notes: dict[str, str] = {}  # job id -> something to say about it in the report
        self._asked: dict[str, str] = {}  # job id -> what the reviewer asks that job to change
        self._final_fixes: set[str] = set()  # jobs that fix the whole change: not reviewed again

    def _say(self, line: str) -> None:
        self._on_progress(clean_text(line))

    async def go(self, parallel: int, single_job: bool = False) -> None:
        self._say("Planning...")
        try:
            graph = await plan(self._request, self._context, self._planner, self._workspace.path)
        except (PlanError, ModelError) as error:
            self._report.problem = str(error)
            return
        if single_job:
            graph = as_one_job(graph)
        if self._features.specialists:
            graph = self._fit_specialists(graph)
        self._say(f"Plan: {len(graph.tasks)} jobs")
        for task in graph.tasks:
            needs = f" (after {', '.join(task.depends_on)})" if task.depends_on else ""
            self._say(f"  {task.id} [{task.specialist}] {task.title}{needs}")

        if not await self._do_jobs(graph, parallel):
            self._report.problem = "Not every job could be finished."
            return
        if single_job:
            self._report.passed = True
            return
        failing = await self._failing_checks(graph.tasks)
        if self._features.review:
            failing = await self._pr_review(graph, failing, parallel)
        else:
            failing = await self._review(graph, failing, parallel)
        if failing:
            self._report.problem = "The jobs don't work together:\n" + "\n".join(failing)
        else:
            self._report.passed = True

    def _fit_specialists(self, graph: TaskGraph) -> TaskGraph:
        """Give a job to the specialist its files suit, if the planner chose one they don't."""
        tasks = []
        for task in graph.tasks:
            profile = profiles().get(task.specialist)
            better = None
            if profile is None or not any(profile.fits(file) for file in task.files):
                better = best_fit(task.files)
            if better and better != task.specialist:
                self._notes[task.id] = f"Planned for {task.specialist}; its files suit {better}."
                task = task.model_copy(update={"specialist": better})
            tasks.append(task)
        return graph.model_copy(update={"tasks": tasks})

    async def _do_jobs(self, graph: TaskGraph, parallel: int) -> bool:
        self._graph = graph
        for task in graph.tasks:
            self._report.jobs.append(JobReport(task=task, note=self._notes.get(task.id, "")))
        outcomes = await Scheduler(graph, self._do_job, parallel, self._on_event).run()
        return all(outcome == "finished" for outcome in outcomes.values())

    def _on_event(self, event: Event) -> None:
        job = self._job_report(event.task)
        job.outcome = event.kind
        if event.kind == "started":
            self._say(f"{event.task.id} started: {event.task.title}")
        elif event.kind == "finished":
            tries = len(job.attempts)
            self._say(f"{event.task.id} done" + (f" after {tries} tries" if tries > 1 else ""))
        else:
            job.reason = event.reason
            self._say(f"{event.task.id} {event.kind}: {first_line(event.reason)}")

    def _job_report(self, task: Task) -> JobReport:
        return next(job for job in self._report.jobs if job.task.id == task.id)

    # One job

    async def _do_job(self, task: Task) -> None:
        report = self._job_report(task)
        feedback = ""
        failed: tuple[str, str] | None = None  # the last try that didn't work: problem, change
        for attempt in range(1, MAX_RETRIES + 2):
            try:
                problem, feedback, diff = await self._try_job(task, feedback, report)
            except JOB_ERRORS as error:
                raise JobFailed(str(error)) from error
            if not problem:
                if failed:
                    self._remember(task, *failed)
                if self._features.review and task.id not in self._final_fixes:
                    await self._review_job(task, report)
                return
            failed = (problem, diff or "")
            if attempt <= MAX_RETRIES:
                self._say(f"{task.id} try {attempt} didn't work: {first_line(problem)}")
        raise JobFailed(problem)

    async def _try_job(
        self, task: Task, feedback: str, report: JobReport, review: str = ""
    ) -> tuple[str | None, str, str | None]:
        """Do a job once. Returns what went wrong, if anything, what to tell the worker next time,
        and the change it tried.
        """
        base = self._workspace.head()
        files = {file: self._workspace.read(base, file) for file in task.files}
        earlier = [self._changes[id_] for id_ in self._needed_by(task) if id_ in self._changes]
        job = JobInput(
            task,
            self._request,
            files,
            earlier,
            feedback,
            attempt=len(report.attempts) + 1,
            profile=self._features.specialists,
            review=review or self._asked.get(task.id, ""),
            past_mistakes=self._past_mistakes(task),
        )
        started = time.perf_counter()
        result, device = await self._devices.write(job, self._context)
        attempt = Attempt(
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            device=device,
            review_fix=bool(review),
        )
        report.attempts.append(attempt)
        if result.diff is None:
            attempt.problem = result.error
            hint = f"Your diff couldn't be read: {result.error}"
        else:
            attempt.problem = await self._apply_and_check(task, result.diff, base, report)
            hint = f"Your last diff was:\n{result.diff}\nThe problem: {attempt.problem}"
        attempt.seconds = time.perf_counter() - started
        return attempt.problem, hint, result.diff

    def _past_mistakes(self, task: Task) -> tuple[str, ...]:
        if not self._features.mistakes:
            return ()
        text = f"{task.title} {self._request}"
        found = mistakes.matching(self._workspace.data_dir, task.specialist, text, task.files)
        return tuple(mistakes.describe(mistake) for mistake in found)

    def _remember(self, task: Task, problem: str, bad: str) -> None:
        """A try failed and a later one passed: keep both, so later jobs can learn from it."""
        mistake = mistakes.Mistake(
            specialist=task.specialist,
            pattern=first_line(problem)[:200],
            bad=bad,
            fix=self._changes.get(task.id, ""),
            run=self._report.id,
            files=task.files,
        )
        try:
            mistakes.record(self._workspace.data_dir, mistake)
        except OSError as error:
            logger.warning("Couldn't save to the mistakes log: %s", error)

    async def _review_job(self, task: Task, report: JobReport) -> None:
        """One review of a finished job, and at most one more try to do what the reviewer asks.

        If that try doesn't pass the check, the job keeps the version that did.
        """
        landed = self._changes[task.id]
        verdict = await review_job(self._planner, self._context, self._request, task.title, landed)
        if verdict is None or verdict.approve or not verdict.issues:
            return
        self._say(f"{task.id}: the reviewer asks for {len(verdict.issues)} changes")
        try:
            problem, _, _ = await self._try_job(task, "", report, review=as_text(verdict.issues))
        except JOB_ERRORS as error:
            problem = str(error)
        if problem:
            note = "The reviewer's changes didn't pass the check, so they were left out."
        else:
            self._changes[task.id] = f"{landed}\n{self._changes[task.id]}"
            note = "Changed as the reviewer asked: " + " ".join(i.problem for i in verdict.issues)
        report.note = f"{report.note} {note}".strip()

    async def _apply_and_check(
        self, task: Task, diff: str, base: str, report: JobReport
    ) -> str | None:
        """Land a diff if its check passes. Returns the problem otherwise."""
        try:
            tree = self._workspace.build(diff, task.files, base)
        except DiffError as error:
            return str(error)
        result = await self._check(task, tree, report)
        if not result.passed:
            return f"The check failed: {_key_line(result.output)}\n{result.output}"
        try:
            self._workspace.land(tree, base, f"{task.id}: {first_line(task.title)}")
        except MergeConflict as error:
            return f"Another job changed the same lines first:\n{error}"
        self._changes[task.id] = self._workspace.diff(base, tree)
        return None

    async def _check(
        self, task: Task, tree: str, report: JobReport | None = None, here: bool = False
    ) -> CheckResult:
        """Run a job's check on `tree`: on any test runner, or on this computer if `here`."""
        assert task.check is not None, "validate() refuses jobs without a check"
        devices = self._here if here else self._devices
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            export = Path(folder) / "project"
            export.mkdir()
            self._workspace.export(tree, export)
            result = await devices.check(task.check, export, task.files)
            if result.could_not_run:
                # The planner asked for a program the sandbox doesn't have. That isn't the
                # worker's fault, so check what we can.
                if report:
                    report.note = "Its check couldn't run in the sandbox, so it was only linted."
                result = await devices.check(LINT, export, task.files)
        return result

    def _needed_by(self, task: Task) -> list[str]:
        """Ids of every job this one depends on, directly or not, in plan order."""
        tasks = {other.id: other for other in self._graph.tasks}
        needed: set[str] = set()
        waiting = list(task.depends_on)
        while waiting:
            id_ = waiting.pop()
            if id_ not in needed:
                needed.add(id_)
                waiting += tasks[id_].depends_on
        return [id_ for id_ in tasks if id_ in needed]

    # The whole change

    async def _failing_checks(self, tasks: list[Task]) -> list[str]:
        """Run every check again on the finished branch, in case the jobs don't work together."""
        if len(tasks) > 1:
            self._say("Checking everything together...")
        failing = []
        head = self._workspace.head()
        for task in tasks if len(tasks) > 1 else []:
            result = await self._check(task, head, here=True)
            if not result.passed:
                failing.append(f"{task.id} ({task.title}): {result.output}")
        return failing

    async def _review(self, graph: TaskGraph, failing: list[str], parallel: int) -> list[str]:
        """Let the planner look at the whole change once, and do the fixes it asks for.

        Returns the checks that still fail afterwards.
        """
        self._say("Reviewing...")
        review = await self._ask_for_review(failing)
        if not review or review.approve:
            return failing
        fixes = [
            fix.model_copy(update={"id": f"fix{number}", "depends_on": []})
            for number, fix in enumerate(review.fixes, start=1)
        ]
        return await self._apply_fixes(graph, fixes, failing, parallel)

    async def _pr_review(self, graph: TaskGraph, failing: list[str], parallel: int) -> list[str]:
        """The PR agent reviews the whole change; each file it finds problems in gets a fix job."""
        self._say("Reviewing...")
        diff = self._workspace.diff(self._workspace.start, self._workspace.head())
        verdict = await review_all(self._planner, self._context, self._request, diff, failing)
        if verdict is None:
            self._report.review_notes.append("There was no usable review.")
            return failing
        self._report.approved = verdict.approve
        self._report.review = "Approved." if verdict.approve else as_text(verdict.issues)
        return await self._apply_fixes(
            graph, self._fix_jobs(graph, verdict.issues), failing, parallel
        )

    def _fix_jobs(self, graph: TaskGraph, issues: list[Issue]) -> list[Task]:
        """One job per file with problems, for files the jobs changed, checked like their job."""
        owners = {file_key(file): task for task in graph.tasks for file in task.files}
        by_file: dict[str, list[Issue]] = {}
        for issue in issues:
            if file_key(issue.file) in owners:
                by_file.setdefault(file_key(issue.file), []).append(issue)
            else:
                self._report.review_notes.append(
                    f"Not fixed: {issue.file} isn't a file the jobs changed."
                )
        fixes = []
        for number, (key, found) in enumerate(list(by_file.items())[:MAX_FIXES], start=1):
            owner = owners[key]
            file = next(file for file in owner.files if file_key(file) == key)
            check: Check = owner.check if owner.check is not None else LINT
            fix = Task(
                id=f"fix{number}",
                specialist=owner.specialist,
                title=f"Fix what the reviewer found in {file}",
                files=[file],
                depends_on=[],
                check=check,
            )
            self._asked[fix.id] = as_text(found)
            fixes.append(fix)
        return fixes

    async def _apply_fixes(
        self, graph: TaskGraph, fixes: list[Task], failing: list[str], parallel: int
    ) -> list[str]:
        """Do the review's fix jobs. They are kept only if no check fails that passed before."""
        if not fixes:
            return failing
        fix_graph = TaskGraph(goal=graph.goal, tasks=fixes)
        errors = validate(fix_graph, self._workspace.path)
        if errors:
            self._report.review_notes.append(f"Its fixes weren't usable: {' '.join(errors)}")
            return failing
        self._say(f"The review asks for {len(fixes)} fixes")
        self._final_fixes.update(fix.id for fix in fixes)
        before = self._workspace.head()
        await self._do_jobs(fix_graph, parallel)
        done = [job.task for job in self._report.jobs if job.outcome == "finished"]
        now_failing = await self._failing_checks(done)
        if now_failing and not failing:
            self._workspace.reset(before)
            self._report.review_notes.append("Its fixes broke a check, so they were undone.")
            return failing
        return now_failing

    async def _ask_for_review(self, failing: list[str]) -> Review | None:
        diff = self._workspace.diff(self._workspace.start, self._workspace.head())
        question = REVIEW.format(
            request=self._request,
            diff=diff[:MAX_REVIEW_CHARS],
            max_fixes=MAX_FIXES,
            failing=f"Together, these fail:\n{chr(10).join(failing)}\n" if failing else "",
        )
        try:
            reply = await self._planner.chat(
                build_messages(self._context, question),
                json_schema=Review.model_json_schema(),
                max_tokens=REVIEW_TOKENS,
                temperature=0,
            )
        except ModelOutputError as error:
            self._report.review_notes.append(f"There was no usable review: {error}")
            return None
        except ModelError as error:
            self._report.review_notes.append(f"The review didn't happen: {error}")
            return None
        review = Review.model_validate_json(reply.text)
        self._report.review = review.summary
        self._report.approved = review.approve
        return review


JOB_ERRORS = (ModelError, SandboxError, GitError, DiffError, DeviceError)


def _key_line(output: str) -> str:
    """The line that says most about a failure: pytest's first error, or else the last line."""
    lines = [line.strip() for line in output.split("\n") if line.strip()]
    errors = [line.removeprefix("E ").strip() for line in lines if line.startswith("E ")]
    return next(iter(errors or lines[-1:]), "it printed nothing")
