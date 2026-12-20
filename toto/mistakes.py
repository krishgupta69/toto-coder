"""The mistakes log: failures that were later fixed, so the next similar job is warned about them.

Each time a job fails a try and a later try passes, a line goes into the project's
`.toto/mistakes.jsonl`. Before a job starts, up to 3 past mistakes of the same specialist that share
words or files with it are added to its prompt. Matching is plain word overlap, with no model and no
embeddings: fast, the same every time, and easy to check by reading the file.
"""

import logging
import re
from pathlib import Path

from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

FILE_NAME = "mistakes.jsonl"
MAX_MATCHES = 3
MAX_CHANGE_CHARS = 600
MAX_SHOWN_CHARS = 300
MIN_WORD = 4
# Words every request and error has, which say nothing about the mistake.
COMMON = {
    "assert",
    "assertionerror",
    "error",
    "failed",
    "file",
    "line",
    "none",
    "return",
    "self",
    "test",
    "tests",
    "that",
    "this",
    "true",
    "false",
    "with",
}


class Mistake(BaseModel):
    """One fixed failure. `pattern` is the line that said what was wrong."""

    specialist: str
    pattern: str
    bad: str
    fix: str
    run: str
    files: list[str] = []


def record(folder: Path, mistake: Mistake) -> None:
    """Add a mistake to the project's log."""
    folder.mkdir(parents=True, exist_ok=True)
    trimmed = mistake.model_copy(
        update={"bad": mistake.bad[:MAX_CHANGE_CHARS], "fix": mistake.fix[:MAX_CHANGE_CHARS]}
    )
    with (folder / FILE_NAME).open("a", encoding="utf-8") as log:
        log.write(trimmed.model_dump_json() + "\n")


def load(folder: Path) -> list[Mistake]:
    """Every readable line of the log. A broken line is skipped, not fatal."""
    path = folder / FILE_NAME
    if not path.exists():
        return []
    mistakes = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            mistakes.append(Mistake.model_validate_json(line))
        except ValidationError:
            logger.warning("Skipped line %d of %s: it isn't a mistake record", number, path)
    return mistakes


def matching(
    folder: Path, specialist: str, text: str, files: list[str], limit: int = MAX_MATCHES
) -> list[Mistake]:
    """Past mistakes of the same specialist that share files or words with a new job.

    The most overlap comes first; among equals, the newest.
    """
    wanted = words(text)
    scored = []
    for age, mistake in enumerate(reversed(load(folder))):
        if mistake.specialist != specialist:
            continue
        shared_files = len(set(mistake.files) & set(files))
        shared_words = len(wanted & words(f"{mistake.pattern} {mistake.bad}"))
        if shared_files or shared_words:
            scored.append((-(2 * shared_files + shared_words), age, mistake))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [mistake for _, _, mistake in scored[:limit]]


def describe(mistake: Mistake) -> str:
    """One short line for a prompt: what went wrong, and the start of the fix."""
    fix = " ".join(
        line[1:].strip()
        for line in mistake.fix.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
    text = f"{mistake.pattern} Fixed by: {fix}" if fix else mistake.pattern
    return text[:MAX_SHOWN_CHARS]


def words(text: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-z_][a-z0-9_]+", text.lower())
        if len(word) >= MIN_WORD and word not in COMMON
    }
