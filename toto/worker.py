"""Ask a model to do one job and return its answer as a clean diff.

The worker only sees text and only returns text. It never reads or writes files, so it can run on
another device without access to the repo.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from toto.diffs import DiffError, parse_diff, render_diff
from toto.graph import CommandCheck, PytestCheck, Task
from toto.models.client import Message, ModelClient, ModelOutputError
from toto.prompts import build_messages

logger = logging.getLogger(__name__)

ATTEMPTS = 2
MAX_TOKENS = 4096
TEMPERATURE = 0.2
MAX_EARLIER_CHARS = 6000

SPECIALIST_RULES = {
    "html": "Write valid, accessible HTML. Connect every label to its field.",
    "css": "Write plain CSS for the classes and tags that the page really uses.",
    "js": "Write plain modern JavaScript without libraries.",
    "python": "Write clear Python 3 using only the standard library. Import everything you use.",
    "tests": "Write pytest tests for what the request asks for. Import the code from the file it "
    "is in. Only test behaviour the request describes, and work out each expected value carefully.",
    "docs": "Write short, plain documentation. Only describe what the code really does.",
}

ANSWER_FORMAT = """Reply with only a unified diff in one ```diff code block.

To change a file that exists, copy a few unchanged lines around each change exactly:
```diff
--- a/greet.py
+++ b/greet.py
@@ -1,3 +1,3 @@
 def greet(name):
-    return "Hi"
+    return f"Hi {name}"
```

To create a file, start every line of it with `+`:
```diff
--- /dev/null
+++ b/notes.txt
@@ -0,0 +1,2 @@
+first line
+second line
```"""


@dataclass(frozen=True)
class JobInput:
    """Everything a worker needs for one job, apart from the shared repo context."""

    task: Task
    request: str
    files: Mapping[str, str | None]  # the job's files; None means the file doesn't exist yet
    earlier: Sequence[str] = ()  # diffs of the jobs this one depends on
    feedback: str = ""  # what went wrong last time


class JobResult(BaseModel):
    """A worker's answer: a diff, or the reason there is none."""

    diff: str | None
    error: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0


async def run_job(job: JobInput, context: str, client: ModelClient) -> JobResult:
    """Ask for a diff. An unusable answer gets one retry that says what was wrong with it."""
    first_messages = build_messages(context, _prompt(job))
    messages = first_messages
    result = JobResult(diff=None)
    existing = {file for file, text in job.files.items() if text is not None}
    for _ in range(ATTEMPTS):
        try:
            reply = await client.chat(messages, max_tokens=MAX_TOKENS, temperature=TEMPERATURE)
        except ModelOutputError as error:
            result.error = str(error)
            messages = build_messages(context, f"{_prompt(job)}\n\n{_retry_note(result.error)}")
            continue
        result.tokens_in += reply.tokens_in
        result.tokens_out += reply.tokens_out
        result.seconds += reply.seconds
        try:
            result.diff = render_diff(parse_diff(reply.text, job.task.files), existing)
        except DiffError as error:
            logger.info("Job %s gave an unusable diff: %s", job.task.id, error)
            result.error = str(error)
            retry: list[Message] = [
                {"role": "assistant", "content": reply.text},
                {"role": "user", "content": _retry_note(result.error)},
            ]
            messages = [*first_messages, *retry]
            continue
        result.error = None
        return result
    return result


def _prompt(job: JobInput) -> str:
    task = job.task
    parts = [
        f"The whole request, for background: {job.request}",
        f"Your job ({task.specialist}): {task.title}",
        SPECIALIST_RULES.get(task.specialist, ""),
        f"Only do your job, and only change these files: {', '.join(task.files)}",
        _check_note(task),
    ]
    if job.earlier:
        changes = "\n".join(job.earlier)[:MAX_EARLIER_CHARS]
        parts.append(f"Already done by earlier jobs:\n{changes}")
    for file, text in job.files.items():
        if text is None:
            parts.append(f"{file} doesn't exist yet.")
        else:
            parts.append(f"{file} now:\n{_fence(text)}")
    parts.append(ANSWER_FORMAT)
    if job.feedback:
        parts.append(f"You tried this job before and it didn't work.\n{job.feedback}")
    return "\n\n".join(part for part in parts if part)


def _check_note(task: Task) -> str:
    if isinstance(task.check, PytestCheck):
        return f"Your change is checked by running pytest on {task.check.path}."
    if isinstance(task.check, CommandCheck):
        return f"Your change is checked by running: {task.check.run}"
    return ""


def _retry_note(error: str) -> str:
    return f"That answer can't be used: {error}\nReply with the whole corrected diff."


def _fence(text: str) -> str:
    """Put text in a code block that its own code blocks can't close."""
    marks = "```"
    while marks in text:
        marks += "`"
    ending = "" if text.endswith("\n") or not text else "\n"
    return f"{marks}\n{text}{ending}{marks}"
