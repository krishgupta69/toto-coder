"""The checks for well-formed files."""

from pathlib import Path

import pytest

from toto.lint_files import find_problem

GOOD = {
    "a.py": "x = 1\n",
    "a.json": '{"a": [1, 2]}',
    "a.toml": 'name = "x"\n',
    "a.css": '/* } */ a::before { content: "}"; } @media print { a { color: red } }',
    "a.html": "<!doctype html><html><body><p>One<p>Two<br><img src=x /><ul><li>A<li>B</ul></html>",
    "a.md": "# Anything goes {",
    "__init__.py": "",
}


@pytest.mark.parametrize("name", GOOD)
def test_good_files(name: str, tmp_path: Path) -> None:
    path = tmp_path / name
    path.write_text(GOOD[name], encoding="utf-8")

    assert find_problem(path) is None


@pytest.mark.parametrize(
    ("name", "text", "problem"),
    [
        ("a.py", "def f(:\n", "isn't valid Python"),
        ("a.json", '{"a": }', "isn't valid JSON"),
        ("a.toml", "a = ", "isn't valid TOML"),
        ("a.css", "a { color: red", "never closed"),
        ("a.css", "a { }\n}", "line 2 closes a block"),
        ("a.html", "<div>\n<span></div>", "line 2 has </div> but </span> was expected"),
        ("a.html", "<form>\n<label>x</label>", "<form> on line 1 is never closed"),
        ("a.html", "just text", "no HTML tags"),
        ("a.md", "  \n", "the file is empty"),
    ],
)
def test_bad_files(name: str, text: str, problem: str, tmp_path: Path) -> None:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")

    assert problem in (find_problem(path) or "")


def test_missing_and_binary_files(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(b"\xff\xfe\x00")

    assert find_problem(tmp_path / "nope.py") == "the file is missing"
    assert find_problem(tmp_path / "a.txt") == "it isn't valid UTF-8 text"


def test_undefined_names_are_found_where_pyflakes_is_installed(tmp_path: Path) -> None:
    pytest.importorskip("pyflakes")
    path = tmp_path / "a.py"
    path.write_text("def slugify(text):\n    return unicodedata.normalize('NFKD', text)\n", "utf-8")

    assert find_problem(path) == "line 2: undefined name 'unicodedata'"
