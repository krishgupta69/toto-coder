"""Turn a request into a job graph."""

import logging
from pathlib import Path

from toto.graph import TaskGraph, validate
from toto.models.client import ModelClient, ModelOutputError
from toto.prompts import build_messages

logger = logging.getLogger(__name__)

ATTEMPTS = 2
MAX_TOKENS = 4096

INSTRUCTIONS = """Split the request below into small jobs. Each job goes to one specialist: html, \
css, js, python, tests or docs.

Rules:
- Use as few jobs as the request needs. Don't add work it doesn't ask for.
- Each job has a short id (t1, t2, ...) and a title that says exactly what to do, including the \
names of functions, classes and routes that other jobs rely on.
- `files` lists every file the job creates or edits, as paths from the top of the repo.
- `depends_on` lists the ids of jobs that must finish first. Only add one when a job needs the \
other job's result, because jobs that don't depend on each other run at the same time.
- A job that writes tests depends on the job that writes the code they test. Tests for something \
new go in a new file named after it.
- `check` is how we know the job worked. Use {"type": "pytest", "path": "<test file>"} for a job \
whose tests exist by then, {"type": "command", "run": "<command>"} for another command, or \
{"type": "lint"} when there is nothing to run yet.

Request: """


class PlanError(Exception):
    """The planner didn't come up with a usable plan. The message is written for the user."""


async def plan(request: str, context: str, client: ModelClient, repo: Path) -> TaskGraph:
    """Ask the planner model for a job graph. A bad plan gets one retry with its errors listed."""
    first_messages = build_messages(context, INSTRUCTIONS + request)
    messages = first_messages
    errors: list[str] = []
    for _ in range(ATTEMPTS):
        try:
            reply = await client.chat(
                messages,
                json_schema=TaskGraph.model_json_schema(),
                max_tokens=MAX_TOKENS,
                temperature=0,
            )
        except ModelOutputError as error:
            errors = [str(error)]
            # There is no reply to show, so add to the question. Some chat templates fail when
            # two user messages follow each other.
            question = f"{INSTRUCTIONS}{request}\n\n{_fix_request(errors)}"
            messages = build_messages(context, question)
        else:
            graph = TaskGraph.model_validate_json(reply.text)
            errors = validate(graph, repo)
            if not errors:
                return graph
            messages = [
                *first_messages,
                {"role": "assistant", "content": reply.text},
                {"role": "user", "content": _fix_request(errors)},
            ]
        logger.info("The plan has problems: %s", errors)
    raise PlanError("The planner couldn't make a valid plan:\n" + _bullets(errors))


def _fix_request(errors: list[str]) -> str:
    return f"Your last plan can't be used:\n{_bullets(errors)}\nReply with a whole corrected plan."


def _bullets(errors: list[str]) -> str:
    return "\n".join(f"- {error}" for error in errors)
