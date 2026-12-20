"""Compare local models on five short coding prompts, to pick one per role.

    uv run python benchmarks/compare_models.py planner worker --repeat 3

The names come from `toto.toml`. Nothing a model writes is executed: diffs are applied with git
and compared with the known fix, pages and plans are parsed, and the two Python functions are only
checked for valid syntax. Read those in the JSON file this writes to `.toto/compare/`.
"""

import ast
import asyncio
import json
import logging
import re
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from graphlib import CycleError, TopologicalSorter
from html.parser import HTMLParser
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer

from toto.config import TotoConfig, load_config
from toto.models.client import ModelError
from toto.models.manager import make_client

SYSTEM = "You are a careful programmer. Reply with exactly what is asked for and nothing else."

SLUGIFY = """Write a Python function `slugify(text: str) -> str` using only the standard library.
- Lowercase the text and turn accented letters into plain ones ("Café" -> "cafe").
- Replace every run of characters other than a-z and 0-9 with one hyphen.
- No hyphen at the start or end. Return "" when nothing is left.
Reply with only the code, in one Python code block."""

PARSE_DURATION = """Write a Python function `parse_duration(text: str) -> int` that turns durations
like "1h30m", "45s" or "2h5s" into seconds, using only the standard library.
- Units are h, m and s. Each may appear at most once, and only in that order.
- Raise ValueError for anything else: "", "90", "5m1h", "1h1h", "-5m", "1h 30m", "1.5h".
Reply with only the code, in one Python code block."""

BUGGY = '''"""Small helpers for lists of numbers."""


def total(values):
    """Return the sum of the values."""
    result = 0
    for value in values:
        result += value
    return result


def largest_gap(values):
    """Return the largest difference between neighbouring values, or 0."""
    largest = 0
    for index in range(1, len(values) - 1):
        gap = abs(values[index] - values[index - 1])
        if gap > largest:
            largest = gap
    return largest


def average(values):
    """Return the mean, or 0 for an empty list."""
    if not values:
        return 0
    return total(values) / len(values)
'''
FIXED = BUGGY.replace("len(values) - 1)", "len(values))")
FIX_BUG = f"""This is `stats.py`:

```python
{BUGGY}```

Bug: `largest_gap([1, 2, 10])` returns 1 but should return 8. Fix it with the smallest change.
Reply with only a unified diff, in one diff code block. Start it with the header lines
`--- a/stats.py` and `+++ b/stats.py`, and give three lines of context."""

SIGNUP_PAGE = """Write a complete `signup.html` page in one file.
- A form that sends a POST to `/signup`, with an email field, a password field and a submit button.
- Both fields are required and each has a `<label>` connected to it with `for`.
- CSS in a `<style>` tag, a page title, and a viewport meta tag so it works on phones.
Reply with only the page, in one HTML code block."""

PLAN = """Split this request into small jobs for a team of specialists: "Add a signup page with an
email and password form, its own stylesheet, a POST /signup endpoint in api/signup.py, and tests
for that endpoint."
Each job has a short id, one specialist, the files it creates or edits, and the ids of jobs that
must finish first. Two jobs must not edit the same file. Jobs that don't need each other must not
depend on each other, so they can run at the same time."""
PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "specialist": {"enum": ["html", "css", "js", "python", "tests", "docs"]},
                    "title": {"type": "string"},
                    "files": {"type": "array", "items": {"type": "string"}},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "specialist", "title", "files", "depends_on"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["tasks"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Prompt:
    name: str
    text: str
    check: Callable[[str], str]  # returns "ok" or what is wrong
    schema: dict[str, Any] | None = None


@dataclass
class Answer:
    model: str
    prompt: str
    verdict: str
    tokens_out: int
    seconds: float
    text: str


def code_block(text: str, language: str) -> str:
    """Return the last code block in this language, or the whole reply if there is none."""
    opening = list(re.finditer(rf"^```{language}[ \t]*\n", text, re.MULTILINE | re.IGNORECASE))
    return text[opening[-1].end() :].partition("\n```")[0] + "\n" if opening else text


def check_python(function: str) -> Callable[[str], str]:
    def check(text: str) -> str:
        try:
            tree = ast.parse(code_block(text, "python"))
        except SyntaxError as error:
            return f"syntax error: {error}"
        names = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
        return "ok" if function in names else f"no {function}()"

    return check


def check_fix(text: str) -> str:
    """Apply the diff the way TOTO would, then compare the code with the known fix."""
    diff = code_block(text, "diff").rstrip("\n") + "\n"
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "stats.py"
        for options in ([], ["--recount"]):
            target.write_text(BUGGY, encoding="utf-8", newline="\n")
            result = subprocess.run(
                ["git", "apply", *options, "-"],
                cwd=folder,
                input=diff.encode(),
                capture_output=True,
                check=False,
            )
            if result.returncode == 0:
                try:
                    tree = ast.parse(target.read_text(encoding="utf-8"))
                except SyntaxError:
                    return "broke the file"
                if ast.dump(tree) != ast.dump(ast.parse(FIXED)):
                    return "applied, but not the expected fix"
                return "ok only with --recount" if options else "ok"
        return f"doesn't apply: {result.stderr.decode(errors='replace').strip()[:150]}"


class PageReader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))


def check_page(text: str) -> str:
    reader = PageReader()
    reader.feed(code_block(text, "html"))

    def find(tag: str) -> list[dict[str, str | None]]:
        return [attrs for name, attrs in reader.tags if name == tag]

    fields = [a for a in find("input") if a.get("type") in ("email", "password")]
    labelled = {attrs.get("for") for attrs in find("label")}
    submits = [a for a in find("button") if a.get("type", "submit") == "submit"]
    submits += [a for a in find("input") if a.get("type") == "submit"]
    form = (find("form") or [{}])[0]
    rules = {
        "form posts to /signup": form.get("action") == "/signup"
        and (form.get("method") or "").lower() == "post",
        "email and password fields": {a["type"] for a in fields} == {"email", "password"},
        "fields are required": bool(fields) and all("required" in a for a in fields),
        "fields have labels": bool(fields) and all(a.get("id") in labelled for a in fields),
        "submit button": bool(submits),
        "style tag": bool(find("style")),
        "title": bool(find("title")),
        "viewport": any(a.get("name") == "viewport" for a in find("meta")),
    }
    missing = [rule for rule, passed in rules.items() if not passed]
    return "ok" if not missing else "missing: " + ", ".join(missing)


def check_plan(text: str) -> str:
    tasks = json.loads(text)["tasks"]
    ids = [task["id"] for task in tasks]
    files = [file for task in tasks for file in task["files"]]
    graph = {task["id"]: set(task["depends_on"]) for task in tasks}
    if len(ids) != len(set(ids)):
        return "duplicate ids"
    if any(needed - set(ids) for needed in graph.values()):
        return "depends on a job that doesn't exist"
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError:
        return "dependency cycle"
    if len(files) != len(set(files)):
        return "two jobs edit the same file"

    def jobs_with(pattern: str) -> list[dict[str, Any]]:
        return [task for task in tasks if any(re.search(pattern, file) for file in task["files"])]

    endpoint = jobs_with(r"api/signup\.py$")
    tests = jobs_with(r"test[^/]*\.py$")
    pages = jobs_with(r"\.(html|css)$")
    if not endpoint or not tests or not pages:
        return "a job is missing"
    if any(endpoint[0]["id"] not in task["depends_on"] for task in tests):
        return "tests don't wait for the endpoint"
    if any(endpoint[0]["id"] in task["depends_on"] for task in pages):
        return "the page waits for the endpoint for no reason"
    if len(pages) < 2:
        return "page and stylesheet are one job"
    return "ok"


PROMPTS = (
    Prompt("slugify", SLUGIFY, check_python("slugify")),
    Prompt("parse_duration", PARSE_DURATION, check_python("parse_duration")),
    Prompt("fix a bug (diff)", FIX_BUG, check_fix),
    Prompt("signup page", SIGNUP_PAGE, check_page),
    Prompt("plan (JSON)", PLAN, check_plan, PLAN_SCHEMA),
)


async def ask(config: TotoConfig, model: str, prompt: Prompt) -> Answer:
    client = make_client(config, model)
    try:
        result = await client.chat(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt.text}],
            json_schema=prompt.schema,
            max_tokens=3000,
            temperature=0.2,
        )
    except ModelError as error:
        return Answer(model, prompt.name, f"no usable answer: {error}", 0, 0.0, "")
    verdict = prompt.check(result.text)
    return Answer(model, prompt.name, verdict, result.tokens_out, result.seconds, result.text)


async def compare(config: TotoConfig, models: list[str], repeat: int, output: Path) -> None:
    answers: list[Answer] = []
    for model in models:
        client = make_client(config, model)
        try:
            # The first request loads the model, which would spoil the first timing.
            await client.chat([{"role": "user", "content": "Hi"}], max_tokens=200, temperature=0)
        except ModelError as error:
            typer.echo(f"\n{model}: skipped, {error}")
            continue
        typer.echo(f"\n{model}{gpu_share(config)}")
        for prompt in PROMPTS:
            runs = [await ask(config, model, prompt) for _ in range(repeat)]
            passed = sum(run.verdict == "ok" for run in runs)
            problems = sorted({run.verdict for run in runs} - {"ok"})
            typer.echo(f"  {prompt.name:<18}{passed}/{repeat}  {'; '.join(problems)}")
            answers += runs
        mine = [answer for answer in answers if answer.model == model and answer.seconds]
        speed = sum(a.tokens_out for a in mine) / max(sum(a.seconds for a in mine), 0.001)
        typer.echo(f"  {speed:.0f} tokens/s, {sum(a.seconds for a in mine):.0f} s in total")
        # Saved after every model, so a crash later on doesn't lose these answers.
        output.write_text(json.dumps([asdict(a) for a in answers], indent=1), encoding="utf-8")


def gpu_share(config: TotoConfig) -> str:
    """How much of the loaded model fits on the GPU. Only Ollama can tell us."""
    try:
        loaded = httpx.get(f"{config.base_url}/api/ps", trust_env=False).json()["models"][0]
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        return ""
    share = loaded["size_vram"] / loaded["size"]
    return f": {loaded['size'] / 1000**3:.1f} GB loaded, {share:.0%} on the GPU"


def main(
    models: Annotated[list[str], typer.Argument(help="Names from toto.toml.")],
    repeat: Annotated[int, typer.Option(min=1, help="Times to ask each prompt.")] = 1,
) -> None:
    logging.basicConfig(level=logging.WARNING)
    output = Path(".toto/compare") / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    asyncio.run(compare(load_config(), models, repeat, output))
    typer.echo(f"\nAnswers saved to {output}")


if __name__ == "__main__":
    typer.run(main)
