"""Read the diffs models write, and turn them into commits without touching the user's files.

A run has its own branch and its own worktree under `.toto/worktrees`. A diff goes through three
steps, and only git ever writes files:

1. `parse_diff` keeps only file names and changed lines, for files the job may change.
2. `Workspace.build` applies it to a private copy of the index. That makes a git tree that can be
   exported and checked, and nothing on disk has changed yet.
3. `Workspace.land` merges that tree into the run's branch, once its check has passed.
"""

import difflib
import os
import re
import tempfile
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from toto.git import GitError, git, git_text
from toto.graph import file_key

HUNK = re.compile(r"^@@+(?:\s+-(\d+)(?:,\d+)?\s+\+\d+(?:,\d+)?\s+@@+)?")
# Lines git prints between files. Dropping them also drops renames, links and mode changes.
GIT_NOISE = re.compile(
    r"^(diff --git |index [0-9a-f]+\.\.|(new|old|deleted) (file )?mode |similarity index |"
    r"dissimilarity index |(rename|copy) (from|to) |Binary files |GIT binary patch)"
)
NO_FILE = "/dev/null"
NORMAL_FILE_MODES = {"100644", "100755"}
MAX_CONFLICT_CHARS = 4000


class DiffError(Exception):
    """The diff can't be used. The message tells the model what to fix."""


class MergeConflict(Exception):
    """Another job changed the same lines first. The message shows the conflict."""


@dataclass
class Hunk:
    """One block of lines, each still starting with ` ` (unchanged), `+` or `-`."""

    start: int
    lines: list[str] = field(default_factory=list)


@dataclass
class FilePatch:
    """The changes to one file."""

    path: str
    deletes_file: bool = False
    hunks: list[Hunk] = field(default_factory=list)


def parse_diff(text: str, allowed: Collection[str]) -> list[FilePatch]:
    """Read a unified diff for some of the `allowed` files.

    Small models often get line numbers and counts wrong while the change itself is right, so the
    counts are ignored and the numbers only serve as a hint. They also leave out the file names or
    the @@ line. That is fine when it's still clear what they mean.
    """
    patches: dict[str, FilePatch] = {}
    patch: FilePatch | None = None
    hunk: Hunk | None = None
    lines = _diff_lines(text)
    if len(allowed) == 1 and not any(line.startswith("+++ ") for line in lines):
        (only_file,) = allowed
        if any(line.startswith("+") for line in lines):
            lines = [f"--- a/{only_file}", f"+++ b/{only_file}", *lines]
    index = 0
    while index < len(lines):
        line = lines[index]
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if line.startswith("--- ") and following.startswith("+++ "):
            old, new = line[4:], following[4:]
            deletes = new.strip() == NO_FILE
            path = _allowed_path(old if deletes else new, allowed)
            patch = patches.setdefault(path, FilePatch(path))
            patch.deletes_file = deletes
            hunk = None
            index += 2
            if index < len(lines) and lines[index][:1] in ("+", "-"):
                hunk = Hunk(start=1)
                patch.hunks.append(hunk)
            continue
        if patch is not None and (match := HUNK.match(line)):
            hunk = Hunk(start=int(match[1] or 1))
            patch.hunks.append(hunk)
        elif GIT_NOISE.match(line):
            hunk = None
        elif hunk is not None and not line.startswith("\\ No newline"):
            # Models sometimes drop the space in front of unchanged lines.
            hunk.lines.append(line if line[:1] in (" ", "+", "-", "") else f" {line}")
        index += 1

    if not patches:
        raise DiffError("There is no diff with `--- a/<file>` and `+++ b/<file>` lines.")
    for patch in patches.values():
        for hunk in patch.hunks:
            while hunk.lines and not hunk.lines[-1]:
                hunk.lines.pop()  # blank lines between hunks, not part of the change
        patch.hunks = [hunk for hunk in patch.hunks if hunk.lines]
        if not patch.hunks:
            raise DiffError(f"The diff for {patch.path} has no changed lines under an @@ line.")
    return list(patches.values())


def render_diff(patches: Iterable[FilePatch], existing: Collection[str]) -> str:
    """Write a clean diff with correct counts. `existing` are the files that already exist."""
    text = []
    for patch in patches:
        if patch.path in existing:
            hunks = patch.hunks
            old = f"a/{patch.path}"
        else:
            hunks = [_new_file_hunk(patch)]
            old = NO_FILE
        text.append(f"--- {old}\n+++ {NO_FILE if patch.deletes_file else f'b/{patch.path}'}\n")
        shift = 0  # how far earlier hunks moved the lines below them
        for hunk in hunks:
            lines = [line or " " for line in hunk.lines]
            removed = sum(line[0] != "+" for line in lines)
            added = sum(line[0] != "-" for line in lines)
            old_start = hunk.start if removed else 0
            new_start = hunk.start + shift if added else 0
            shift += added - removed
            text.append(f"@@ -{old_start},{removed} +{new_start},{added} @@\n")
            text += [f"{line}\n" for line in lines]
    return "".join(text)


class Workspace:
    """A run's branch, and the worktree where finished jobs are merged into it."""

    def __init__(self, repo: Path, run_id: str) -> None:
        self.branch = f"toto/run-{run_id}"
        try:
            self._repo = Path(git_text(repo, "rev-parse", "--show-toplevel"))
            self.start = git_text(repo, "rev-parse", "--verify", "HEAD^{commit}")
        except GitError as error:
            raise GitError(f"{repo} must be a git repository with at least one commit.") from error
        self.data_dir = self._repo / ".toto"
        if self.data_dir.resolve() != self._repo.resolve() / ".toto":
            raise GitError(
                f"{self.data_dir} is a link to another place, so TOTO won't write to it."
            )
        self.path = self.data_dir / "worktrees" / run_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Makes git ignore the folder without changing the project's own .gitignore.
        (self.data_dir / ".gitignore").write_text("*\n", encoding="utf-8")
        git(self._repo, "worktree", "add", "-b", self.branch, str(self.path), self.start)

    def close(self, keep_branch: bool = True) -> None:
        """Remove the worktree, so that the branch can be checked out normally."""
        git(self._repo, "worktree", "remove", "--force", str(self.path))
        if not keep_branch:
            git(self._repo, "branch", "--delete", "--force", self.branch)

    def head(self) -> str:
        """The commit that has every job finished so far."""
        return git_text(self.path, "rev-parse", "HEAD")

    def read(self, commit: str, file: str) -> str | None:
        """A file's text in a commit, or None if it isn't there. Never follows links."""
        content = self._read_bytes(commit, file)
        return None if content is None else _decode(file, content).replace("\r\n", "\n")

    def build(self, diff: str, allowed: Collection[str], base: str) -> str:
        """Apply a diff on top of `base` and return the id of the resulting git tree."""
        patches = parse_diff(diff, allowed)
        with tempfile.TemporaryDirectory() as folder:
            env = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
            git(self.path, "read-tree", base, env=env)
            existing = set()
            for patch in patches:
                content = self._read_bytes(base, patch.path)
                if content is not None:
                    existing.add(patch.path)
                    _place_hunks(patch, _decode(patch.path, content))
                    if content and not content.endswith(b"\n"):
                        self._add_final_newline(patch.path, content, env)
            before = git_text(self.path, "write-tree", env=env)
            text = render_diff(patches, existing).encode()
            # Every hunk is already in its exact place, so it may have no context lines around it.
            options = ("--cached", "--unidiff-zero", "--whitespace=nowarn", "-")
            try:
                git(self.path, "apply", *options, input=text, env=env)
            except GitError as error:
                raise DiffError(f"git can't apply the diff: {error}") from error
            tree = git_text(self.path, "write-tree", env=env)
        if tree == before:
            raise DiffError("The diff changes nothing: the lines it removes and adds are the same.")
        self._verify_changes(base, tree, allowed)
        return tree

    def export(self, tree: str, folder: Path) -> None:
        """Write a tree's files into `folder`."""
        with tempfile.TemporaryDirectory() as index_folder:
            env = {"GIT_INDEX_FILE": str(Path(index_folder) / "index")}
            git(self.path, "read-tree", tree, env=env)
            prefix = f"{folder.as_posix()}/"
            git(self.path, "checkout-index", "--all", "--force", f"--prefix={prefix}", env=env)

    def land(self, tree: str, base: str, message: str) -> None:
        """Merge the changes between `base` and `tree` into the branch as one commit."""
        patch = self._patch("--binary", "--full-index", base, tree)
        try:
            git(self.path, "apply", "--3way", "--index", "--whitespace=nowarn", "-", input=patch)
        except GitError as error:
            output = git(self.path, "diff", "--no-ext-diff", "--no-color")
            conflict = output.decode("utf-8", errors="replace")
            self.reset(self.head())
            raise MergeConflict((conflict or str(error))[:MAX_CONFLICT_CHARS]) from error
        git(self.path, "commit", "--quiet", "--file=-", input=message.encode(), env=self._author())

    def reset(self, commit: str) -> None:
        """Move the branch to `commit` and drop everything after it."""
        git(self.path, "reset", "--hard", "--quiet", commit)

    def diff(self, old: str, new: str) -> str:
        """The changes between two commits or trees, for people and models to read."""
        return self._patch(old, new).decode("utf-8", errors="replace")

    def _patch(self, *args: str) -> bytes:
        # `diff-tree` ignores the user's diff settings, such as a custom diff tool or no prefixes.
        return git(self.path, "diff-tree", "-r", "-p", "--no-renames", *args)

    def _read_bytes(self, commit: str, file: str) -> bytes | None:
        entry = git_text(self.path, "ls-tree", commit, "--", file)
        if not entry:
            return None
        mode, kind, id_ = entry.split("\t")[0].split()
        if kind != "blob" or mode not in NORMAL_FILE_MODES:
            raise DiffError(f"{file} is a link or a folder, not a normal file.")
        return git(self.path, "cat-file", "blob", id_)

    def _add_final_newline(self, file: str, content: bytes, env: dict[str, str]) -> None:
        """End the file with a newline first, because diffs can't be relied on to mention it."""
        ending = b"\r\n" if b"\r\n" in content else b"\n"
        id_ = git_text(self.path, "hash-object", "-w", "--stdin", input=content + ending)
        mode = git_text(self.path, "ls-files", "--stage", "--", file, env=env).split()[0]
        git(self.path, "update-index", "--cacheinfo", f"{mode},{id_},{file}", env=env)

    def _verify_changes(self, base: str, tree: str, allowed: Collection[str]) -> None:
        """Ask git what really changed, in case the diff was read wrongly above."""
        changes = git(self.path, "diff-tree", "-r", "-z", "--no-renames", base, tree)
        fields = changes.decode("utf-8", errors="replace").split("\0")
        allowed_keys = {file_key(file) for file in allowed}
        for info, path in zip(fields[::2], fields[1::2], strict=False):
            old_mode, new_mode = info.lstrip(":").split()[:2]
            if file_key(path) not in allowed_keys:
                raise DiffError(f"The diff changes {path}, which isn't one of this job's files.")
            if new_mode not in NORMAL_FILE_MODES | {"000000"} or (
                old_mode in NORMAL_FILE_MODES and new_mode not in (old_mode, "000000")
            ):
                raise DiffError(f"The diff changes what kind of file {path} is.")

    def _author(self) -> dict[str, str]:
        """Commit as the user, or as TOTO when git doesn't know who the user is."""
        try:
            git(self.path, "config", "user.email")
            git(self.path, "config", "user.name")
        except GitError:
            name, email = "TOTO Coder", "toto@localhost"
            return {
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": email,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email,
            }
        return {}


def diff_files(old: Mapping[str, str | None], new: Mapping[str, str]) -> str:
    """Work out the diff between files. A file that is None in `old` is new."""
    patches = []
    for path, text in new.items():
        a, b = (_split_lines(content or "") for content in (old[path], text))
        matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
        patch = FilePatch(path)
        for group in matcher.get_grouped_opcodes(3):
            hunk = Hunk(start=group[0][1] + 1)
            for kind, a1, a2, b1, b2 in group:
                if kind == "equal":
                    hunk.lines += [f" {line}" for line in a[a1:a2]]
                else:
                    hunk.lines += [f"-{line}" for line in a[a1:a2]]
                    hunk.lines += [f"+{line}" for line in b[b1:b2]]
            patch.hunks.append(hunk)
        if patch.hunks:
            patches.append(patch)
    return render_diff(patches, {path for path, text in old.items() if text is not None})


def new_run_id(now: str) -> str:
    """A readable id that stays unique when two runs start in the same second."""
    return f"{now}-{os.urandom(2).hex()}"


def _diff_lines(text: str) -> list[str]:
    """Lines inside the code blocks of a reply, or all of them if there are no code blocks."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not any(line.startswith("```") for line in lines):
        return lines
    inside, kept = False, []
    for line in lines:
        # Code blocks inside the changed files start with ` `, `+` or `-`, so they don't count.
        if line.startswith("```"):
            inside = not inside or line.strip() != "```"
        elif inside:
            kept.append(line)
    return kept


def _allowed_path(name: str, allowed: Collection[str]) -> str:
    """Match a name from a diff header to one of the job's files."""
    name = name.split("\t")[0].strip().strip('"').replace("\\", "/")
    candidates = [str(PurePosixPath(name))]
    if name[:2] in ("a/", "b/"):
        candidates.insert(0, str(PurePosixPath(name[2:])))
    by_key = {file_key(file): file for file in allowed}
    for candidate in candidates:
        if file_key(candidate) in by_key:
            return by_key[file_key(candidate)]
    raise DiffError(
        f"The diff changes {candidates[0]}, but this job may only change: {', '.join(allowed)}."
    )


def _decode(file: str, content: bytes) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise DiffError(f"{file} isn't a text file.") from error


def _place_hunks(patch: FilePatch, content: str) -> None:
    """Find where each hunk belongs in the current file and set its real line number.

    Spaces at the end of a line don't have to match. The file's own version of every unchanged and
    removed line is put into the hunk, which also takes care of Windows line endings.
    """
    current = _split_lines(content)
    keys = [line.rstrip() for line in current]
    ending = "\r" if "\r\n" in content else ""
    for hunk in patch.hunks:
        lines = [line or " " for line in hunk.lines]
        old = [line[1:].rstrip() for line in lines if line[0] != "+"]
        if not old and current:
            raise DiffError(
                f"{patch.path} already exists, but the diff only adds lines. Include unchanged "
                "lines around each change, so its place is clear."
            )
        hunk.start = _find(old, keys, hunk.start - 1, patch.path) + 1
        real = iter(current[hunk.start - 1 :])
        hunk.lines = [
            f"{line}{ending}" if line[0] == "+" else f"{line[0]}{next(real)}" for line in lines
        ]
    patch.hunks.sort(key=lambda hunk: hunk.start)


def _split_lines(text: str) -> list[str]:
    """Split only at line breaks git knows. `splitlines` also splits at form feeds and others."""
    return text.removesuffix("\n").split("\n") if text else []


def _find(old: list[str], keys: list[str], hint: int, file: str) -> int:
    """Return the index where the lines `old` start. `hint` settles it when several places fit."""
    places = [i for i in range(len(keys) - len(old) + 1) if keys[i : i + len(old)] == old]
    if hint in places:
        return hint
    if len(places) == 1:
        return places[0]
    if places:
        raise DiffError(
            f"The change fits {len(places)} places in {file}. Include more unchanged lines "
            "around it."
        )
    missing = next((line for line in old if line not in keys), None)
    if missing is None:
        raise DiffError(f"The diff's unchanged and removed lines aren't in this order in {file}.")
    raise DiffError(
        f"This line from the diff isn't in {file}: {missing!r}. Copy unchanged and removed lines "
        "exactly from the current file."
    )


def _new_file_hunk(patch: FilePatch) -> Hunk:
    if patch.deletes_file:
        raise DiffError(f"The diff deletes {patch.path}, which doesn't exist.")
    lines = [line or "+" for hunk in patch.hunks for line in hunk.lines]
    if any(line[0] == "-" for line in lines):
        raise DiffError(f"{patch.path} doesn't exist yet, so there is nothing to remove from it.")
    # In a new file, "unchanged" lines can only mean new ones.
    return Hunk(start=1, lines=[f"+{line[1:]}" for line in lines])
