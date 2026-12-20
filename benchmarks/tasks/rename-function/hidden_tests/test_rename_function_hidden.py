import ast
from pathlib import Path

import scores
from report import summary


def test_the_new_name_works():
    assert scores.average_score([1, 2, 3]) == 2
    assert scores.average_score([]) == 0


def test_the_old_name_is_gone_everywhere():
    assert not hasattr(scores, "calc")
    for path in [Path("scores.py"), Path("report.py"), *Path("tests").glob("*.py")]:
        names = {
            node.id if isinstance(node, ast.Name) else getattr(node, "name", None)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        }
        aliases = {
            alias.name for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.ImportFrom) for alias in node.names
        }
        assert "calc" not in names | aliases, path


def test_the_report_is_unchanged():
    assert summary("Ana", [4, 5]) == "Ana: average 4.5, best 5"
    assert summary("Bo", []) == "Bo: average 0.0, best 0"
