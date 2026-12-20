"""Turn a request into a job graph."""

import logging
import shlex
from pathlib import Path

from toto.graph import (
    Check,
    CommandCheck,
    LintCheck,
    PytestCheck,
    Task,
    TaskGraph,
    file_key,
    validate,
)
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
- Keep all changes to one file in one job. Never split a file over several jobs.
- Code and its tests belong in the same job, because then the code can be fixed when a test fails. \
List both files and check the job with pytest on the test file. Only make a job for the tests \
specialist when the request is only about tests.
- Tests for something new go in a new file named after it.
- `check` is how we know the job worked. Use {"type": "pytest", "path": "<test file>"} for a job \
that writes or fixes something with tests, and {"type": "lint"} for pages, styles, docs and \
anything else without tests. Use {"type": "command", "run": "<command>"} only for a script that is \
already in the repo.
- Checks run offline with Python 3.12, its standard library and pytest. Nothing else is installed.
- Don't add tests to a request that doesn't ask for them, unless the job writes new Python code.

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
                return merge_tests_into_code(graph)
            messages = [
                *first_messages,
                {"role": "assistant", "content": reply.text},
                {"role": "user", "content": _fix_request(errors)},
            ]
        logger.info("The plan has problems: %s", errors)
    raise PlanError("The planner couldn't make a valid plan:\n" + _bullets(errors))


def merge_tests_into_code(graph: TaskGraph) -> TaskGraph:
    """Put a tests job into the code job it belongs to, so a failing test can be fixed.

    Small planners like to split "add a function with tests" in two. Then the tests job finds the
    bug but may not touch the code, and the code job is long done. A tests job is merged when it
    clearly belongs to one code job without a check of its own: it depends on that job only, or it
    depends on nothing and that job is the only code in the plan.
    """
    tasks = {task.id: task for task in graph.tasks}
    for tests in graph.tasks:
        if tests.specialist != "tests" or not isinstance(tests.check, PytestCheck):
            continue
        unchecked_code = [
            task.id
            for task in tasks.values()
            if task.specialist in ("python", "js") and isinstance(task.check, LintCheck)
        ]
        if len(tests.depends_on) == 1:
            code_id = tests.depends_on[0]
        elif not tests.depends_on and len(unchecked_code) == 1:
            code_id = unchecked_code[0]
        else:
            continue
        if code_id not in unchecked_code:
            continue
        code = tasks[code_id]
        tasks[code.id] = code.model_copy(
            update={
                "title": f"{code.title}. Also: {tests.title}",
                "files": list(dict.fromkeys([*code.files, *tests.files])),
                "check": tests.check,
            }
        )
        del tasks[tests.id]
        for id_, task in tasks.items():
            if tests.id in task.depends_on:
                needs = [code.id if needed == tests.id else needed for needed in task.depends_on]
                tasks[id_] = task.model_copy(update={"depends_on": list(dict.fromkeys(needs))})
    return graph.model_copy(update={"tasks": list(tasks.values())})


def as_one_job(graph: TaskGraph) -> TaskGraph:
    """The whole plan as a single job, for the baseline that `toto bench` compares TOTO with."""
    files = list({file_key(file): file for task in graph.tasks for file in task.files}.values())
    tests = [task.check.path for task in graph.tasks if isinstance(task.check, PytestCheck)]
    check: Check = LintCheck(type="lint")
    if len(tests) == 1:
        check = PytestCheck(type="pytest", path=tests[0])
    elif tests:
        paths = " ".join(shlex.quote(f"./{path}") for path in dict.fromkeys(tests))
        check = CommandCheck(type="command", run=f"python -m pytest -q -p no:cacheprovider {paths}")
    specialists = [task.specialist for task in graph.tasks]
    job = Task(
        id="all",
        specialist=max(set(specialists), key=specialists.count),
        title="Do the whole request in one go",
        files=files,
        depends_on=[],
        check=check,
    )
    return graph.model_copy(update={"tasks": [job]})


def _fix_request(errors: list[str]) -> str:
    return f"Your last plan can't be used:\n{_bullets(errors)}\nReply with a whole corrected plan."


def _bullets(errors: list[str]) -> str:
    return "\n".join(f"- {error}" for error in errors)
