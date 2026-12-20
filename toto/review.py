"""The PR agent: reads a change the way a reviewer would and lists what is wrong with it, as JSON.

It reviews each job's change once, right after its check passed, and the whole change at the end.
Each issue names a file, a line if it knows one, the problem and the fix, so it can become a job.
"""

import logging

from pydantic import BaseModel, Field, ValidationError

from toto.models.client import ModelClient, ModelError, ModelOutputError
from toto.prompts import build_messages

logger = logging.getLogger(__name__)

MAX_ISSUES = 5
REVIEW_TOKENS = 2048
MAX_DIFF_CHARS = 24000

RULES = """Only report real problems: the change doesn't do what was asked, it has a bug, or it \
breaks something else. Not style, not extra features, not more tests, not things that are only a \
matter of taste. For each problem give the file, the line in the new version of the file if you \
know it, what is wrong and how to fix it. If nothing is wrong, approve it with no issues."""

ONE_JOB = (
    """You review one teammate's change before it is merged.

The user's request: {request}

The teammate's job: {title}

The change passed the job's own check. This is the change:
{diff}

"""
    + RULES
)

WHOLE = (
    """You review the whole change your team made for a request, before it is merged.

The user's request: {request}

Every job's own check passed. {failing}This is the change:
{diff}

"""
    + RULES
)


class Issue(BaseModel):
    file: str
    line: int | None = None
    problem: str
    fix: str


class Verdict(BaseModel):
    approve: bool
    issues: list[Issue] = Field(default=[], max_length=MAX_ISSUES)


async def review_job(
    client: ModelClient, context: str, request: str, title: str, diff: str
) -> Verdict | None:
    """Review one job's change. None if the reviewer gave no usable answer."""
    return await _ask(
        client, context, ONE_JOB.format(request=request, title=title, diff=_cut(diff))
    )


async def review_all(
    client: ModelClient, context: str, request: str, diff: str, failing: list[str]
) -> Verdict | None:
    """Review the whole change, told which checks fail when the jobs are put together."""
    note = f"Together, these fail:\n{chr(10).join(failing)}\n" if failing else ""
    question = WHOLE.format(request=request, failing=note, diff=_cut(diff))
    return await _ask(client, context, question)


def as_text(issues: list[Issue]) -> str:
    """Issues as a list a worker can act on."""
    lines = []
    for issue in issues:
        where = f"{issue.file} line {issue.line}" if issue.line else issue.file
        lines.append(f"- {where}: {issue.problem} Fix: {issue.fix}")
    return "\n".join(lines)


async def _ask(client: ModelClient, context: str, question: str) -> Verdict | None:
    try:
        reply = await client.chat(
            build_messages(context, question),
            json_schema=Verdict.model_json_schema(),
            max_tokens=REVIEW_TOKENS,
            temperature=0,
        )
        verdict = Verdict.model_validate_json(reply.text)
    except (ModelOutputError, ValidationError) as error:
        logger.info("The review had no usable answer: %s", error)
        return None
    except ModelError as error:
        logger.warning("The review didn't happen: %s", error)
        return None
    if verdict.approve:
        return verdict.model_copy(update={"issues": []})  # approved means nothing to fix
    return verdict


def _cut(diff: str) -> str:
    if len(diff) <= MAX_DIFF_CHARS:
        return diff
    return diff[:MAX_DIFF_CHARS] + "\n(The rest of the change is cut off here.)"
