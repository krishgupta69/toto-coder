"""Run git without letting it run anything else.

A project's git hooks often run its tests or build. In a TOTO run that would be model-written code
outside the sandbox, so every call switches hooks off.
"""

import os
import subprocess
from pathlib import Path

SAFE_SETTINGS = {
    "core.hooksPath": "/dev/null",
    "core.fsmonitor": "false",
    "commit.gpgSign": "false",
    # Same bytes on every system: no line ending changes, and links are written as plain files.
    "core.autocrlf": "false",
    "core.symlinks": "false",
    "core.quotePath": "false",
    "core.longPaths": "true",
}


# Literal pathspecs: a file called `*.py` must not match every Python file.
FIXED_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_LITERAL_PATHSPECS": "1", "LC_ALL": "C"}


class GitError(Exception):
    """A git command failed. The message is what git said."""


def git(
    folder: Path, *args: str, input: bytes | None = None, env: dict[str, str] | None = None
) -> bytes:
    """Run a git command in `folder` and return its output."""
    settings = [part for key, value in SAFE_SETTINGS.items() for part in ("-c", f"{key}={value}")]
    # GIT_DIR and friends are set when TOTO is started from a git hook, and would point elsewhere.
    clean = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        result = subprocess.run(
            ["git", *settings, *args],
            cwd=folder,
            input=input if input is not None else b"",
            capture_output=True,
            env=clean | FIXED_ENV | (env or {}),
            check=False,
        )
    except FileNotFoundError as error:
        raise GitError("TOTO needs git, and it isn't installed.") from error
    except OSError as error:
        raise GitError(f"Can't run git in {folder}: {error}") from error
    if result.returncode != 0:
        message = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
        raise GitError(message or f"git {args[0]} failed")
    return result.stdout


def git_text(
    folder: Path, *args: str, input: bytes | None = None, env: dict[str, str] | None = None
) -> str:
    """Like `git`, for commands that print one short text such as a commit id."""
    return git(folder, *args, input=input, env=env).decode("utf-8", errors="replace").strip()
