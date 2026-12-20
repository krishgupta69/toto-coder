"""Ask a model to do one job and return its answer as a clean diff.

The worker only sees text and only returns text. It never reads or writes files, so it can run on
another device without access to the repo.
"""

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from toto.diffs import DiffError, diff_files, parse_diff, render_diff
from toto.graph import CommandCheck, PytestCheck, Task, file_key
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

DIFF_FORMAT = """Reply with only a unified diff in one ```diff code block.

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

ONE_FILE_FORMAT = """Reply with only the complete new content of {file} in one code block. Write \
out the whole file, including the parts that stay the same, and change only what your job needs."""

MANY_FILES_FORMAT = """Reply with the complete new content of every file you change, each in its \
own code block with the file's path on the line before it. Write out whole files, including the \
parts that stay the same, and change only what your job needs."""

# Small models write whole files far more reliably than diffs (see D24), but that costs as many
# tokens as the file is long, so bigger files are changed with diffs.
WHOLE_FILE_CHARS = 8000
# "# ... rest of the code" instead of the code itself would delete that code.
PLACEHOLDER = re.compile(
    r"^\s*(#|//|/\*|<!--)\s*(\.\.\.|…|\(?(the )?(rest|remainder) of |existing code)",
    re.IGNORECASE | re.MULTILINE,
)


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
            result.diff = _read_answer(reply.text, job)
        except DiffError as error:
            logger.info("Job %s gave an unusable answer: %s", job.task.id, error)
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


def _wants_whole_files(job: JobInput) -> bool:
    return sum(len(text or "") for text in job.files.values()) <= WHOLE_FILE_CHARS


def _answer_format(job: JobInput) -> str:
    if not _wants_whole_files(job):
        return DIFF_FORMAT
    files = job.task.files
    return ONE_FILE_FORMAT.format(file=files[0]) if len(files) == 1 else MANY_FILES_FORMAT


def _read_answer(text: str, job: JobInput) -> str:
    """Turn a model's answer into a clean diff, whichever of the two formats it used."""
    existing = {file for file, content in job.files.items() if content is not None}
    looks_like_a_diff = re.search(r"^```diff|^(\+\+\+ |@@ )", text, re.MULTILINE)
    if looks_like_a_diff or not _wants_whole_files(job):
        return render_diff(parse_diff(text, job.task.files), existing)
    new = _read_files(text, job.task.files)
    for file, content in new.items():
        if PLACEHOLDER.search(content) and not PLACEHOLDER.search(job.files[file] or ""):
            raise DiffError(f"{file} has a placeholder comment where code should be. Write it out.")
    diff = diff_files(job.files, new)
    if not diff:
        raise DiffError("The answer is the same as the current file, so nothing would change.")
    return diff


def _read_files(text: str, files: Sequence[str]) -> dict[str, str]:
    """Read whole files out of code blocks. Returns file name -> new content."""
    blocks = _code_blocks(text)
    if len(files) == 1:
        if files[0].lower().endswith(".md"):
            content = _markdown_file(text)
        else:
            # A reply without any code block is usually just the file.
            content = blocks[0][1] if blocks else text
        if not content.strip():
            raise DiffError("The answer is empty.")
        return {files[0]: _with_one_newline(content)}
    found = {}
    for label, content in blocks:
        # The longest match first, so `b/app.py` isn't mistaken for `app.py`.
        for file in sorted(files, key=len, reverse=True):
            if file in label.replace("\\", "/"):
                found[file] = _with_one_newline(content)
                break
    if not found:
        raise DiffError(f"Put the path of each file before its code block: {', '.join(files)}.")
    return found


def _with_one_newline(content: str) -> str:
    return content.strip("\n") + "\n"


def _markdown_file(text: str) -> str:
    """Markdown files have code blocks of their own, so only take off a block around everything."""
    outer = re.search(r"^```(?:markdown|md)?[ \t]*\n(.*)^```", text, re.DOTALL | re.MULTILINE)
    first = re.search(r"^```.*$", text, re.MULTILINE)
    return outer[1] if outer and first and outer.start() == first.start() else text


def _code_blocks(text: str) -> list[tuple[str, str]]:
    """Find code blocks as (the text just before the block and after its marks, content)."""
    blocks: list[tuple[str, str]] = []
    label, marks, content = "", "", []
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if not marks and stripped.startswith("```"):
            marks = "`" * (len(stripped) - len(stripped.lstrip("`")))
            label, content = f"{label} {stripped.lstrip('`')}", []
        elif marks and stripped == marks:
            blocks.append((label, "\n".join(content)))
            label, marks = "", ""
        elif marks:
            content.append(line)
        elif stripped:
            label = stripped
    if marks and content:
        blocks.append((label, "\n".join(content)))  # the closing marks are missing
    return blocks


def _prompt(job: JobInput) -> str:
    task = job.task
    parts = [
        f"The whole request, for background: {job.request}",
        f"Your job ({task.specialist}): {task.title}",
        SPECIALIST_RULES.get(task.specialist, ""),
        SPECIALIST_RULES["tests"] if _also_writes_tests(task) else "",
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
    parts.append(_answer_format(job))
    if job.feedback:
        parts.append(f"You tried this job before and it didn't work.\n{job.feedback}")
    return "\n\n".join(part for part in parts if part)


def _also_writes_tests(task: Task) -> bool:
    return (
        task.specialist != "tests"
        and len(task.files) > 1
        and isinstance(task.check, PytestCheck)
        and any(file_key(file) == file_key(task.check.path) for file in task.files)
    )


def _check_note(task: Task) -> str:
    if isinstance(task.check, PytestCheck):
        return (
            f"Your change is checked by running pytest on {task.check.path}. Only Python's "
            "standard library and pytest are installed."
        )
    if isinstance(task.check, CommandCheck):
        return f"Your change is checked by running: {task.check.run}"
    return ""


def _retry_note(error: str) -> str:
    return f"That answer can't be used: {error}\nReply again with the whole corrected answer."


def _fence(text: str) -> str:
    """Put text in a code block that its own code blocks can't close."""
    marks = "```"
    while marks in text:
        marks += "`"
    ending = "" if text.endswith("\n") or not text else "\n"
    return f"{marks}\n{text}{ending}{marks}"
