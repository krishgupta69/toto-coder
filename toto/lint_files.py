"""Check that files are well formed. Runs inside the sandbox, so it only uses the standard library.

Usage: python lint_files.py FILE... (exit code 1 and a list of problems if something is wrong)
"""

import ast
import json
import re
import sys
import tomllib
from html.parser import HTMLParser
from pathlib import Path

VOID_TAGS = frozenset(
    ("area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source")
    + ("track", "wbr")
)
# HTML lets authors leave out the closing tag of these.
OPTIONAL_END_TAGS = frozenset(
    ("html", "head", "body", "p", "li", "dt", "dd", "option", "optgroup", "colgroup", "rt", "rp")
    + ("thead", "tbody", "tfoot", "tr", "td", "th")
)


def find_problem(path: Path) -> str | None:
    """Say what is wrong with a file, or return None if it looks fine."""
    if not path.is_file():
        return "the file is missing"
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return "it isn't valid UTF-8 text"
    if not text.strip() and path.name not in ("__init__.py", ".gitkeep", "py.typed"):
        return "the file is empty"
    checker = CHECKERS.get(path.suffix.lower())
    return checker(text) if checker else None


def check_python(text: str) -> str | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError) as error:
        return f"it isn't valid Python: {error}"
    try:
        from pyflakes import checker, messages
    except ImportError:
        return None  # only the sandbox image has it
    serious = (
        messages.UndefinedName,
        messages.UndefinedLocal,
        messages.UndefinedExport,
        messages.ReturnOutsideFunction,
    )
    found = [m for m in checker.Checker(tree).messages if isinstance(m, serious)]
    if not found:
        return None
    return "; ".join(f"line {m.lineno}: {m.message % m.message_args}" for m in found[:5])


def check_json(text: str) -> str | None:
    try:
        json.loads(text)
    except (ValueError, RecursionError) as error:
        return f"it isn't valid JSON: {error}"
    return None


def check_toml(text: str) -> str | None:
    try:
        tomllib.loads(text)
    except (ValueError, RecursionError) as error:
        return f"it isn't valid TOML: {error}"
    return None


def check_css(text: str) -> str | None:
    text = re.sub(r"/\*.*?\*/|\"[^\"\n]*\"|'[^'\n]*'", "", text, flags=re.DOTALL)
    depth = 0
    for number, line in enumerate(text.splitlines(), start=1):
        for character in line:
            depth += {"{": 1, "}": -1}.get(character, 0)
            if depth < 0:
                return f"line {number} closes a block that was never opened"
    return "a block is never closed with }" if depth else None


class _TagChecker(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.open: list[tuple[str, int]] = []
        self.seen = 0
        self.problem: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.seen += 1
        if tag not in VOID_TAGS | OPTIONAL_END_TAGS:
            self.open.append((tag, self.getpos()[0]))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.seen += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID_TAGS | OPTIONAL_END_TAGS or self.problem:
            return
        if self.open and self.open[-1][0] == tag:
            self.open.pop()
        else:
            expected = f"</{self.open[-1][0]}>" if self.open else "no closing tag"
            self.problem = f"line {self.getpos()[0]} has </{tag}> but {expected} was expected"


def check_html(text: str) -> str | None:
    checker = _TagChecker()
    checker.feed(text)
    checker.close()
    if checker.problem:
        return checker.problem
    if checker.open:
        tag, line = checker.open[-1]
        return f"<{tag}> on line {line} is never closed"
    return None if checker.seen else "it has no HTML tags"


CHECKERS = {
    ".py": check_python,
    ".json": check_json,
    ".toml": check_toml,
    ".css": check_css,
    ".html": check_html,
    ".htm": check_html,
}


def main(files: list[str]) -> int:
    problems = [(file, find_problem(Path(file))) for file in files]
    for file, problem in problems:
        if problem:
            sys.stdout.write(f"{file}: {problem}\n")
    return int(any(problem for _, problem in problems))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
