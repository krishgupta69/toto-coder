"""A short text description of a repo, small enough for a local model to read.

The same repo always gives the same text. Every prompt starts with it, so the model server can
reuse the work it did on it for the previous prompt.
"""

import ast
import re
import subprocess
import warnings
from pathlib import Path, PurePosixPath

CHARS_PER_TOKEN = 4  # a rough average that needs no tokenizer
MAX_FILE_BYTES = 500_000  # bigger files are usually generated; list them without a summary
HEADER = "Files in this repo, with the functions and classes they define:"

JS_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
JS_NAMES = re.compile(
    r"""^[ \t]*(?:export[ \t]+)?(?:default[ \t]+)?(?:declare[ \t]+)?(?:abstract[ \t]+)?
    (?:
        (?:async[ \t]+)?function[ \t]*\*?[ \t]*(?P<function>[\w$]+)
      | class[ \t]+(?P<class>[\w$]+)
      | (?:const|let|var)[ \t]+(?P<arrow>[\w$]+)[^=\n]*=[ \t]*(?:async[ \t]*)?
        (?:function\b|(?:\([^)\n]*\)|[\w$]+)[^=\n]*=>)
    )""",
    re.MULTILINE | re.VERBOSE,
)


class ContextError(Exception):
    """The folder can't be described. The message is written for the user."""


def estimate_tokens(text: str) -> int:
    return -(-len(text) // CHARS_PER_TOKEN)


def build_repo_context(repo: Path, token_budget: int) -> str:
    """List the repo's files with a summary of each, within about `token_budget` tokens.

    Over budget, summaries go first and then whole files, least important first: tests before
    other code, and files deep in the tree before files near the top.
    """
    files = _git_files(repo)
    summaries = {file: _summarise(repo / file) for file in files}
    least_important_first = sorted(files, key=_importance, reverse=True)
    budget = token_budget * CHARS_PER_TOKEN
    size = len(_render(files, summaries))

    for file in least_important_first:
        if size <= budget:
            break
        if summaries[file]:
            size -= len(f": {summaries[file]}")
            summaries[file] = ""

    if size > budget:
        budget -= len(_hidden_line(len(files)))
    hidden = set()
    for file in least_important_first:
        if size <= budget:
            break
        size -= len(f"{file}\n")
        hidden.add(file)
    return _render([file for file in files if file not in hidden], summaries, len(hidden))


def _render(files: list[str], summaries: dict[str, str], hidden: int = 0) -> str:
    lines = [f"{file}: {summaries[file]}" if summaries[file] else file for file in files]
    if not files and not hidden:
        lines.append("(no files yet)")
    return "\n".join([HEADER, *lines]) + (_hidden_line(hidden) if hidden else "")


def _hidden_line(count: int) -> str:
    return f"\n... and {count} more files"


def _importance(file: str) -> tuple[bool, int, str]:
    """Sort key, most important first."""
    path = PurePosixPath(file)
    is_test = "test" in path.name.lower() or any(
        part.lower() in ("test", "tests") for part in path.parts[:-1]
    )
    return is_test, len(path.parts), file


def _git_files(repo: Path) -> list[str]:
    """Files git tracks, sorted. Names with control characters are left out of prompts."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, check=True
        )
    except FileNotFoundError as error:
        raise ContextError("TOTO needs git, and it isn't installed.") from error
    except subprocess.CalledProcessError as error:
        raise ContextError(f"{repo} isn't a git repository.") from error
    names = result.stdout.decode("utf-8", errors="replace").split("\0")
    return sorted({name for name in names if name and name.isprintable()})


def _summarise(path: Path) -> str:
    """Name the functions and classes in a file, or return nothing if that isn't possible."""
    suffix = path.suffix.lower()
    if suffix != ".py" and suffix not in JS_SUFFIXES:
        return ""
    try:
        # A link could point to a file outside the repo.
        if path.is_symlink() or path.stat().st_size > MAX_FILE_BYTES:
            return ""
        source = path.read_bytes()
    except OSError:
        return ""  # deleted but still tracked
    names = _python_names(source) if suffix == ".py" else _js_names(source)
    return ", ".join(names)


def _python_names(source: bytes) -> list[str]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # about the repo's code, not ours
            tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    names = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names.append(f"{node.name}()")
        elif isinstance(node, ast.ClassDef):
            methods = [
                f"{item.name}()"
                for item in node.body
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
                and not item.name.startswith("_")
            ]
            names.append(f"class {node.name}" + (f" [{', '.join(methods)}]" if methods else ""))
    return names


def _js_names(source: bytes) -> list[str]:
    text = source.decode("utf-8", errors="replace")
    names = []
    for match in JS_NAMES.finditer(text):
        if match["class"]:
            names.append(f"class {match['class']}")
        else:
            names.append(f"{match['function'] or match['arrow']}()")
    return list(dict.fromkeys(names))
