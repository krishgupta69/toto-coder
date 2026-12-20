"""Good tests pass on the real stack and fail on stacks with planted bugs."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REAL = Path("stack.py").read_text(encoding="utf-8")
BUGS = {
    "pop takes the bottom item": ("return self._items.pop()", "return self._items.pop(0)"),
    "peek takes the item off": ("return self._items[-1]", "return self._items.pop()"),
    "size is one too big": ("return len(self._items)", "return len(self._items) + 1"),
    "pop on empty gives None": (
        'raise EmptyStackError("the stack is empty")\n        return self._items.pop()',
        "return None\n        return self._items.pop()",
    ),
    "push adds to the bottom": ("self._items.append(item)", "self._items.insert(0, item)"),
}


def run_tests_against(code, folder):
    shutil.copytree(".", folder, ignore=shutil.ignore_patterns("hidden_tests", "__pycache__"))
    (folder / "stack.py").write_text(code, encoding="utf-8")
    command = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"]
    result = subprocess.run(
        [*command, "tests/test_stack.py"], cwd=folder, capture_output=True, timeout=60
    )
    return result.returncode


def test_stack_py_is_unchanged():
    assert "self._items.pop(0)" not in REAL
    assert REAL.count("raise EmptyStackError") == 2


def test_the_tests_pass_on_the_real_stack(tmp_path):
    assert run_tests_against(REAL, tmp_path / "real") == 0


@pytest.mark.parametrize("bug", BUGS)
def test_the_tests_catch_a_planted_bug(bug, tmp_path):
    old, new = BUGS[bug]
    assert old in REAL
    assert run_tests_against(REAL.replace(old, new, 1), tmp_path / "bug") != 0
