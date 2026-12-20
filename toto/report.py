"""What happened in a run, as data and as a Markdown file."""

from pathlib import Path

from pydantic import BaseModel

from toto.graph import CommandCheck, PytestCheck, Task
from toto.text import clean_text


class Attempt(BaseModel):
    """One try at a job. `problem` is None if it worked."""

    problem: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0
    device: str = "this computer"
    review_fix: bool = False  # a try to do what the reviewer asked, after the job had passed


class JobReport(BaseModel):
    """A job, every try at it, and how it ended."""

    task: Task
    outcome: str = "not started"
    reason: str = ""
    note: str = ""
    attempts: list[Attempt] = []


class RunReport(BaseModel):
    """Everything about a run. `branch` is None if no job was finished."""

    id: str
    request: str
    branch: str | None
    passed: bool = False
    problem: str = ""
    jobs: list[JobReport] = []
    review: str = ""
    approved: bool | None = None
    review_notes: list[str] = []
    seconds: float = 0.0
    planner_tokens_in: int = 0
    planner_tokens_out: int = 0
    planner_seconds: float = 0.0
    path: Path | None = None


def write_report(report: RunReport, folder: Path) -> Path:
    """Write `report.md` into the run's folder and return its path."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "report.md"
    path.write_text(render_report(report), encoding="utf-8")
    return path


def render_report(report: RunReport) -> str:
    jobs = report.jobs
    tokens_in = report.planner_tokens_in + sum(a.tokens_in for job in jobs for a in job.attempts)
    tokens_out = report.planner_tokens_out + sum(a.tokens_out for job in jobs for a in job.attempts)
    parts = [
        f"# Run {report.id}",
        f"**Result: {'passed' if report.passed else 'failed'}**",
        f"**Request:** {report.request}",
        f"- Branch: {f'`{report.branch}`' if report.branch else 'none, nothing was finished'}"
        f"\n- Time: {report.seconds:.0f} s"
        f"\n- Tokens: {tokens_in} read, {tokens_out} written",
    ]
    if report.problem:
        parts.append(f"## What went wrong\n\n{_code(report.problem)}")
    if jobs:
        parts += ["## Jobs", _job_table(jobs), "## Details", *map(_job_details, jobs)]
    if report.review or report.review_notes:
        verdict = {True: "Approved. ", False: "Asked for changes. ", None: ""}[report.approved]
        parts.append(
            "## Review\n\n" + "\n\n".join([f"{verdict}{report.review}", *report.review_notes])
        )
    return clean_text("\n\n".join(part.strip() for part in parts)) + "\n"


def _job_table(jobs: list[JobReport]) -> str:
    rows = [
        "| Job | Specialist | What | Needs | Tries | Result | Time | Tokens written |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for job in jobs:
        cells = [
            job.task.id,
            job.task.specialist,
            job.task.title,
            ", ".join(job.task.depends_on) or "-",
            str(len(job.attempts)),
            job.outcome,
            f"{sum(a.seconds for a in job.attempts):.0f} s",
            str(sum(a.tokens_out for a in job.attempts)),
        ]
        rows.append(f"| {' | '.join(_cell(cell) for cell in cells)} |")
    return "\n".join(rows)


def _written_by(job: JobReport) -> str:
    """Which device wrote the change that landed: worth knowing when you read the branch."""
    landed = [attempt for attempt in job.attempts if attempt.problem is None]
    return landed[-1].device if landed else ""


def _job_details(job: JobReport) -> str:
    check = job.task.check
    if isinstance(check, PytestCheck):
        how = f"pytest on `{check.path}`"
    elif isinstance(check, CommandCheck):
        how = f"the command `{check.run}`"
    else:
        how = "a lint check"
    lines = [
        f"### {job.task.id}: {_cell(job.task.title)}",
        f"Files: {', '.join(f'`{file}`' for file in job.task.files)}. Checked with {how}.",
    ]
    if job.note:
        lines.append(job.note)
    if job.outcome == "skipped":
        lines.append(f"Skipped: {job.reason}.")
    for number, attempt in enumerate(job.attempts, start=1):
        if attempt.problem:
            lines.append(f"Try {number} didn't work:\n\n{_code(attempt.problem)}")
        else:
            lines.append(f"Try {number} passed its check.")
    if any(attempt.device != "this computer" for attempt in job.attempts):
        lines.append(f"Written by: {_written_by(job) or 'nobody, it never passed'}.")
    return "\n\n".join(lines)


def _cell(text: str) -> str:
    """Keep text on one line and inside its table cell."""
    return " ".join(text.split()).replace("|", "\\|")


def _code(text: str) -> str:
    """Show text as it is. Model output can't end the block early."""
    marks = "```"
    while marks in text:
        marks += "`"
    return f"{marks}text\n{text.strip()}\n{marks}"
