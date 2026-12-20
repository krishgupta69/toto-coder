"""Reading model diffs and landing them, in a real git repo that is never the user's own."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from toto.diffs import DiffError, MergeConflict, Workspace, diff_files, parse_diff
from toto.git import GitError

APP = "def one():\n    return 1\n\n\ndef two():\n    return 2\n\n\ndef three():\n    return 3\n"


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
    command = ["git", "-C", str(repo), *identity, *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Made once and copied for each test, because starting git is slow on Windows."""
    folder = tmp_path_factory.mktemp("template")
    (folder / "app.py").write_bytes(APP.encode())
    (folder / "windows.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    (folder / "no_newline.txt").write_bytes(b"one\ntwo")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "core.autocrlf", "false")
    git(folder, "add", ".")
    git(folder, "commit", "-q", "-m", "start")
    return folder


@pytest.fixture
def repo(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "repo"))


@pytest.fixture
def workspace(repo: Path) -> Workspace:
    return Workspace(repo, "test")


def change(old: str, new: str, file: str = "app.py", context: str = "def two():") -> str:
    return f"--- a/{file}\n+++ b/{file}\n@@ -5,2 +5,2 @@\n {context}\n-    {old}\n+    {new}\n"


def new_file(file: str, *lines: str) -> str:
    added = "".join(f"+{line}\n" for line in lines)
    return f"--- /dev/null\n+++ b/{file}\n@@ -0,0 +1,{len(lines)} @@\n{added}"


def build(workspace: Workspace, diff: str, *allowed: str) -> str:
    return workspace.build(diff, allowed or ("app.py",), workspace.head())


def land(workspace: Workspace, diff: str, *allowed: str) -> None:
    base = workspace.head()
    workspace.land(build(workspace, diff, *allowed), base, "t1: a change")


# A good change


def test_a_good_diff_lands_on_the_branch_and_nowhere_else(repo: Path, workspace: Workspace) -> None:
    before = git(repo, "rev-parse", "main")

    land(workspace, change("return 2", "return 22"))

    assert workspace.read(workspace.head(), "app.py") == APP.replace("return 2", "return 22")
    assert (workspace.path / "app.py").read_text() == APP.replace("return 2", "return 22")
    assert (repo / "app.py").read_text() == APP
    assert git(repo, "rev-parse", "main") == before
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo, "log", "--format=%s", "main..toto/run-test") == "t1: a change"


def test_new_and_deleted_files(workspace: Workspace) -> None:
    land(workspace, new_file("pkg/new.py", "x = 1", "", "y = 2"), "pkg/new.py")
    assert workspace.read(workspace.head(), "pkg/new.py") == "x = 1\n\ny = 2\n"

    land(
        workspace,
        "--- a/pkg/new.py\n+++ /dev/null\n@@ -1,3 +0,0 @@\n-x = 1\n-\n-y = 2\n",
        "pkg/new.py",
    )
    assert workspace.read(workspace.head(), "pkg/new.py") is None


def test_build_changes_nothing_on_disk_and_export_writes_the_result(
    workspace: Workspace, tmp_path: Path
) -> None:
    tree = build(workspace, change("return 2", "return 22"))
    folder = tmp_path / "export"
    workspace.export(tree, folder)

    assert (workspace.path / "app.py").read_text() == APP
    assert (folder / "app.py").read_text() == APP.replace("return 2", "return 22")
    assert not (folder / ".git").exists()


def test_closing_keeps_the_branch(repo: Path, workspace: Workspace) -> None:
    land(workspace, change("return 2", "return 22"))
    workspace.close()

    assert not workspace.path.exists()
    git(repo, "checkout", "-q", "toto/run-test")
    assert "return 22" in (repo / "app.py").read_text()


# Sloppy diffs with the right change


@pytest.mark.parametrize(
    "diff",
    [
        change("return 2", "return 22").replace("@@ -5,2 +5,2 @@", "@@ -1,9 +1,7 @@ def two():"),
        change("return 2", "return 22").replace("@@ -5,2 +5,2 @@", "@@ ... @@"),
        change("return 2", "return 22").replace(" def two", "def two"),
        change("return 2", "return 22").replace("a/app.py", "app.py").replace("b/app.py", "app.py"),
        change("return 2", "return 22").replace("\n", "\r\n"),
        "Here you go:\n```diff\n" + change("return 2", "return 22") + "```\nDone!",
        "```diff\nA diff block:\n```diff\n" + change("return 2", "return 22") + "```",
        "diff --git a/app.py b/app.py\nindex 123..456 100644\n" + change("return 2", "return 22"),
        change("return 2", "return 22") + "\\ No newline at end of file\n\n\n",
    ],
    ids=[
        "wrong counts",
        "no line numbers",
        "missing space",
        "no a/ and b/",
        "Windows line endings",
        "code block",
        "block in a block",
        "git headers",
        "extra lines at the end",
    ],
)
def test_sloppy_diffs_still_work(workspace: Workspace, diff: str) -> None:
    tree = build(workspace, diff)

    assert workspace.read(tree, "app.py") == APP.replace("return 2", "return 22")


def test_changes_in_two_places_and_two_files(workspace: Workspace) -> None:
    diff = (
        "```diff\n" + change("return 2", "return 22") + "@@ -9,2 +9,2 @@\n def three():\n"
        "-    return 3\n+    return 33\n```\nand\n```diff\n" + new_file("b.py", "b = 1") + "```"
    )

    tree = build(workspace, diff, "app.py", "b.py")

    assert "return 22" in (text := workspace.read(tree, "app.py") or "")
    assert "return 33" in text
    assert workspace.read(tree, "b.py") == "b = 1\n"


def test_code_blocks_inside_a_changed_file_are_kept(workspace: Workspace) -> None:
    diff = "```diff\n" + new_file("README.md", "# Hi", "```python", "x = 1", "```") + "```"

    tree = build(workspace, diff, "README.md")

    assert workspace.read(tree, "README.md") == "# Hi\n```python\nx = 1\n```\n"


def test_windows_line_endings_in_the_file_are_kept(workspace: Workspace) -> None:
    diff = "--- a/windows.txt\n+++ b/windows.txt\n@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n"

    land(workspace, diff, "windows.txt")

    assert (workspace.path / "windows.txt").read_bytes() == b"one\r\nTWO\r\nthree\r\n"


def test_a_file_without_a_final_newline(workspace: Workspace) -> None:
    diff = "--- a/no_newline.txt\n+++ b/no_newline.txt\n@@ -1,2 +1,2 @@\n one\n-two\n+TWO\n"

    land(workspace, diff, "no_newline.txt")

    assert (workspace.path / "no_newline.txt").read_bytes() == b"one\nTWO\n"


# Diffs that must be refused


@pytest.mark.parametrize(
    ("diff", "problem"),
    [
        (change("return 2", "return 22", file="other.py"), "changes other.py, but"),
        (change("return 2", "return 22", file="../../evil.py"), "changes ../../evil.py, but"),
        (new_file(".git/hooks/pre-commit", "evil"), "may only change: app.py"),
        ("I changed it for you!", "There is no diff"),
        ("--- a/app.py\n+++ b/app.py\n", "has no changed lines"),
        (change("return 2", "return 2"), "changes nothing"),
        (change("return 999", "return 22"), r"isn't in app.py: '    return 999'"),
        (change("return 3", "return 22"), "aren't in this order in app.py"),
        (new_file("app.py", "print('replaced')"), "already exists, but the diff only adds"),
    ],
    ids=[
        "file not listed",
        "path outside the repo",
        "git hook",
        "no diff",
        "no lines",
        "same line again",
        "a line that isn't there",
        "lines from two places",
        "existing file as new",
    ],
)
def test_bad_diffs_are_refused(workspace: Workspace, diff: str, problem: str) -> None:
    with pytest.raises(DiffError, match=problem):
        build(workspace, diff)


def test_a_change_that_fits_several_places_needs_a_right_line_number(workspace: Workspace) -> None:
    land(workspace, new_file("same.py", "x = 1", "", "x = 1"), "same.py")
    diff = "--- a/same.py\n+++ b/same.py\n@@ -{line} +{line} @@\n-x = 1\n+x = 2\n"

    with pytest.raises(DiffError, match="fits 2 places in same.py"):
        build(workspace, diff.format(line=9), "same.py")
    tree = build(workspace, diff.format(line=3), "same.py")
    assert workspace.read(tree, "same.py") == "x = 1\n\nx = 2\n"


@pytest.mark.parametrize(
    "diff",
    [
        "--- a/new.py\n+++ b/new.py\n@@ -1 +1 @@\n def f():\n+    return 1\n",
        "--- /dev/null\n+++ b/new.py\n+def f():\n+    return 1\n",
        "```diff\n+def f():\n+    return 1\n```",
    ],
    ids=["lines marked as unchanged", "no @@ line", "no file name"],
)
def test_sloppy_new_files_still_work(workspace: Workspace, diff: str) -> None:
    tree = build(workspace, diff, "new.py")

    assert workspace.read(tree, "new.py") == "def f():\n    return 1\n"


def test_nothing_can_be_removed_from_a_new_file(workspace: Workspace) -> None:
    diff = "--- a/new.py\n+++ b/new.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"

    with pytest.raises(DiffError, match="new.py doesn't exist yet"):
        build(workspace, diff, "new.py")


@pytest.mark.parametrize(
    "new",
    [
        APP.replace("return 2", "return 22"),
        "import os\n\n" + APP + "\n\ndef four():\n    return 4\n",
        APP.replace("return 1", "return 11").replace("return 3", "return 33"),
        "x = '\x0c'\n",
    ],
    ids=["middle", "both ends", "two places", "everything, with a form feed"],
)
def test_a_diff_between_files_gives_the_new_file_back(workspace: Workspace, new: str) -> None:
    tree = build(workspace, diff_files({"app.py": APP}, {"app.py": new}))

    assert workspace.read(tree, "app.py") == new


def test_the_same_files_have_no_diff() -> None:
    assert diff_files({"app.py": APP}, {"app.py": APP}) == ""


def test_a_diff_cannot_make_a_link(workspace: Workspace) -> None:
    diff = "new file mode 120000\n" + new_file("link", "../../../etc/passwd")

    tree = build(workspace, diff, "link")

    assert git(workspace.path, "ls-tree", tree, "link").startswith("100644 blob")


def test_links_already_in_the_repo_are_not_followed(repo: Path) -> None:
    id_ = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=b"../outside.txt",
        capture_output=True,
        check=True,
    ).stdout.decode()
    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{id_.strip()},link")
    git(repo, "commit", "-q", "-m", "link")
    workspace = Workspace(repo, "links")

    with pytest.raises(DiffError, match="link is a link"):
        workspace.read(workspace.head(), "link")
    workspace.export(workspace.head(), repo.parent / "export")
    assert (repo.parent / "export" / "link").read_text() == "../outside.txt"
    assert not (repo.parent / "export" / "link").is_symlink()


def test_the_projects_git_hooks_never_run(repo: Path) -> None:
    marker = repo.parent / "hook-ran"
    for name in ("pre-commit", "commit-msg", "post-checkout", "post-commit", "pre-applypatch"):
        hook = repo / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\ntouch '{marker.as_posix()}'\n", encoding="utf-8")
        hook.chmod(0o755)

    workspace = Workspace(repo, "hooks")
    land(workspace, change("return 2", "return 22"))
    workspace.close()

    assert not marker.exists()


def test_personal_git_settings_do_not_break_diffs(repo: Path) -> None:
    git(repo, "config", "diff.noprefix", "true")
    git(repo, "config", "diff.external", "false")
    git(repo, "config", "apply.whitespace", "error")
    workspace = Workspace(repo, "settings")

    land(workspace, change("return 2", "return 22  "))

    assert "return 22  \n" in (workspace.read(workspace.head(), "app.py") or "")


# Two jobs at once


def test_changes_to_different_places_are_merged(workspace: Workspace) -> None:
    base = workspace.head()
    two = workspace.build(change("return 2", "return 22"), ["app.py"], base)
    three = change("return 3", "return 33", context="def three():")
    other = workspace.build(three, ["app.py"], base)

    workspace.land(two, base, "two")
    workspace.land(other, base, "three")

    text = workspace.read(workspace.head(), "app.py") or ""
    assert "return 22" in text
    assert "return 33" in text


def test_a_conflict_is_reported_and_leaves_the_branch_clean(workspace: Workspace) -> None:
    base = workspace.head()
    first = workspace.build(change("return 2", "return 22"), ["app.py"], base)
    second = workspace.build(change("return 2", "return 222"), ["app.py"], base)
    workspace.land(first, base, "first")
    landed = workspace.head()

    with pytest.raises(MergeConflict) as caught:
        workspace.land(second, base, "second")

    assert "<<<<<<<" in str(caught.value)
    assert "return 22" in str(caught.value)
    assert "return 222" in str(caught.value)
    assert workspace.head() == landed
    assert git(workspace.path, "status", "--porcelain") == ""
    land(workspace, change("return 22", "return 5"))


def test_parse_diff_ignores_case_and_slashes_in_names() -> None:
    (patch,) = parse_diff(new_file("PKG\\App.py", "x"), ["pkg/app.py"])

    assert patch.path == "pkg/app.py"


def test_a_project_cannot_redirect_totos_folder(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(repo / ".toto"))
    else:
        (repo / ".toto").symlink_to(outside, target_is_directory=True)

    with pytest.raises(GitError, match="is a link"):
        Workspace(repo, "redirected")
    assert list(outside.iterdir()) == []
