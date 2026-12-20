"""The repo description: content, budget and repeatability."""

import subprocess
import time
from pathlib import Path

import pytest

from toto import context
from toto.context import ContextError, build_repo_context, estimate_tokens

FILES = {
    "README.md": "# Hello",
    "app.py": "import os\n\nclass App:\n    def run(self): ...\n    def _hide(self): ...\n\n"
    "async def main():\n    def inner(): ...\n",
    "web/menu.ts": "export default class Menu {}\nexport async function open() {}\n"
    "const close = (now: boolean) => {}\nconst toggle = async x => x\nconst size = 3\n"
    "  // function notReal() {}\n",
    "tests/test_app.py": "def test_run(): ...\n",
    "broken.py": "def oops(:\n",
    "empty.py": "",
}


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    for name, text in FILES.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (folder / ".gitignore").write_text("secret.py\n", encoding="utf-8")
    (folder / "secret.py").write_text("def password(): ...", encoding="utf-8")
    git(folder, "init")
    git(folder, "add", ".")
    return folder


def test_lists_files_with_their_functions_and_classes(repo: Path) -> None:
    assert build_repo_context(repo, 1000).splitlines() == [
        context.HEADER,
        ".gitignore",
        "README.md",
        "app.py: class App [run()], main()",
        "broken.py",
        "empty.py",
        "tests/test_app.py: test_run()",
        "web/menu.ts: class Menu, open(), close(), toggle()",
    ]


def test_the_same_repo_always_gives_the_same_text(repo: Path) -> None:
    first = build_repo_context(repo, 40)
    (repo / "app.py").touch()

    assert build_repo_context(repo, 40) == first


def test_over_budget_summaries_go_before_files_and_tests_go_first(repo: Path) -> None:
    full = build_repo_context(repo, 1000)

    smaller = build_repo_context(repo, estimate_tokens(full) - 1)

    assert smaller == full.replace("tests/test_app.py: test_run()", "tests/test_app.py")


@pytest.mark.parametrize("budget", range(25, 90, 5))
def test_stays_within_the_budget(repo: Path, budget: int) -> None:
    assert estimate_tokens(build_repo_context(repo, budget)) <= budget


def test_says_how_many_files_are_left_out(repo: Path) -> None:
    text = build_repo_context(repo, 30)

    shown = text.splitlines()[1:-1]
    assert text.splitlines()[-1] == f"... and {7 - len(shown)} more files"
    assert "tests/test_app.py" not in shown


def test_a_repo_without_files(tmp_path: Path) -> None:
    git(tmp_path, "init")

    assert build_repo_context(tmp_path, 100) == f"{context.HEADER}\n(no files yet)"


def test_deleted_and_huge_files_are_only_named(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "app.py").unlink()
    monkeypatch.setattr(context, "MAX_FILE_BYTES", 10)

    lines = build_repo_context(repo, 1000).splitlines()

    assert "app.py" in lines
    assert "web/menu.ts" in lines


def test_a_folder_outside_git_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ContextError, match="not a git repository"):
        build_repo_context(tmp_path, 100)


@pytest.mark.parametrize("line", ["const " + "a" * 200_000, "let a " * 40_000])
def test_odd_javascript_does_not_slow_it_down(repo: Path, line: str) -> None:
    (repo / "web" / "menu.ts").write_text(line, encoding="utf-8")
    started = time.perf_counter()

    build_repo_context(repo, 1000)

    assert time.perf_counter() - started < 5
