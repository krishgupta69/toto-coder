"""Run a job's check on model-written code, as if that code were hostile.

In Docker the code gets no network, no files from this computer, no rights, and limits on memory,
CPU, processes, disk and time. The project is streamed into memory inside the container, so nothing
is mounted and nothing has to be cleaned up. `sandbox = "local"` is for your own devices only: it
protects against accidents, not against hostile code.
"""

import asyncio
import hashlib
import logging
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import IO, Literal

from pydantic import BaseModel

from toto.graph import Check, CommandCheck, PytestCheck
from toto.text import clean_text

logger = logging.getLogger(__name__)

SandboxMode = Literal["docker", "local"]

CHECK_TIMEOUT_S = 60
CONTAINER_START_S = 30  # extra time for Docker itself before we step in
WAKE_UP_WAITS_S = (1, 3)
MAX_PROJECT_MB = 400
MAX_OUTPUT_CHARS = 4000
READ_SIZE = 65536

DOCKERFILE = """\
FROM python:3.12-slim
RUN pip install --no-cache-dir --disable-pip-version-check pytest==9.2.0 pyflakes==4.1.0
"""
# The tag changes with the Dockerfile, so an old image is never used by mistake.
IMAGE = f"toto-sandbox:{hashlib.sha256(DOCKERFILE.encode()).hexdigest()[:12]}"

DOCKER_LIMITS = (
    *("--network", "none"),
    *("--memory", "2g", "--memory-swap", "2g"),  # the same number means no swap on top
    *("--cpus", "2", "--pids-limit", "256"),
    *("--cap-drop", "ALL", "--security-opt", "no-new-privileges"),
    *("--user", "65534:65534", "--read-only"),
    *("--tmpfs", "/work:rw,exec,nosuid,nodev,size=512m,mode=1777"),
    *("--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=256m,mode=1777"),
    *("--workdir", "/work", "--env", "HOME=/tmp", "--env", "PYTHONDONTWRITEBYTECODE=1"),
    *("--log-driver", "none"),  # otherwise Docker would save endless output to disk
    "--init",
)
# Unpack the project from stdin, then run the check with an empty stdin.
UNPACK_AND_RUN = 'tar -xf - -C /work || exit 125; exec "$@" < /dev/null'
DOCKER_FAILED = 125  # Docker's own exit code for "the container didn't start"
KILLED = 137
CANNOT_RUN = {126, 127}


class SandboxError(Exception):
    """The sandbox itself doesn't work, which says nothing about the code being checked."""


class CheckResult(BaseModel):
    """How a check went. `output` is the end of what it printed."""

    passed: bool
    exit_code: int | None
    output: str
    seconds: float

    @property
    def could_not_run(self) -> bool:
        """The command doesn't exist in the sandbox, so the check says nothing about the code."""
        return self.exit_code in CANNOT_RUN


async def run_check(
    check: Check,
    workspace: Path,
    files: Sequence[str],
    mode: SandboxMode = "docker",
    timeout_s: float = CHECK_TIMEOUT_S,
) -> CheckResult:
    """Run `check` on a copy of `workspace`. `files` are the job's own files, for lint checks."""
    command = _command(check, files)
    if mode == "docker":
        return await _run_in_docker(command, workspace, timeout_s)
    return await _run_locally(command, workspace, timeout_s)


def ensure_ready(mode: SandboxMode) -> None:
    """Raise a helpful error now if checks won't be able to run later."""
    if mode == "local":
        logger.warning(
            'Model-written code will run directly on this computer (sandbox = "local"). '
            "Only do this on your own devices. Docker is the safe choice."
        )
        return
    if not _docker_answers("version"):
        raise SandboxError("Docker isn't running. Start Docker Desktop and try again.")
    if not _docker_answers("image", "inspect", IMAGE):
        raise SandboxError("The sandbox image isn't built yet. Run: toto sandbox build")


def _docker_answers(*args: str) -> bool:
    """Whether a Docker command works, with a few seconds for Docker to wake up.

    Docker Desktop sleeps after some idle minutes, and the first command after that can fail.
    """
    for wait_s in (*WAKE_UP_WAITS_S, None):
        if _docker(*args).returncode == 0:
            return True
        if wait_s is not None:
            time.sleep(wait_s)
    return False


def build_image() -> None:
    """Build the image checks run in. The only step that needs the internet, and only once."""
    result = _docker("build", "--tag", IMAGE, "-", input=DOCKERFILE.encode(), capture=False)
    if result.returncode != 0:
        raise SandboxError("Docker couldn't build the sandbox image. Is Docker Desktop running?")


def _docker(
    *args: str, input: bytes = b"", capture: bool = True
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["docker", *args], input=input, capture_output=capture, check=False, timeout=900
        )
    except FileNotFoundError as error:
        raise SandboxError("Docker isn't installed. Get it from docker.com.") from error
    except subprocess.TimeoutExpired as error:
        raise SandboxError("Docker isn't answering. Restart Docker Desktop.") from error


def _command(check: Check, files: Sequence[str]) -> list[str]:
    if isinstance(check, PytestCheck):
        # `./` keeps a path that starts with a dash from being read as an option.
        options = ["-q", "--color=no", "--tb=short", "-p", "no:cacheprovider"]
        return ["python", "-m", "pytest", *options, f"./{check.path}"]
    if isinstance(check, CommandCheck):
        return ["sh", "-c", check.run]
    script = Path(__file__).with_name("lint_files.py").read_text(encoding="utf-8")
    # -I ignores the project folder, where a file called `json.py` could replace the real module.
    return ["python", "-I", "-c", script, *files]


async def _run_in_docker(command: list[str], workspace: Path, timeout_s: float) -> CheckResult:
    name = f"toto-check-{uuid.uuid4().hex}"
    arguments = [
        *("docker", "run", "--rm", "--interactive", "--pull", "never", "--name", name),
        *DOCKER_LIMITS,
        IMAGE,
        # A second timer inside the container still works if TOTO itself is killed.
        *("timeout", "--signal=KILL", str(timeout_s)),
        *("sh", "-c", UNPACK_AND_RUN, "sh", *command),
    ]
    with tempfile.TemporaryFile() as archive:
        await asyncio.to_thread(pack_project, workspace, archive)
        started = time.perf_counter()
        try:
            process = await asyncio.create_subprocess_exec(
                *arguments,
                stdin=archive,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except FileNotFoundError as error:
            raise SandboxError("Docker isn't installed. Get it from docker.com.") from error
        try:
            output = await asyncio.wait_for(_read_end(process), timeout_s + CONTAINER_START_S)
        except TimeoutError:
            output = "The container didn't stop in time."
        finally:
            if process.returncode is None:
                # Killing the `docker` command alone would leave the container running.
                await asyncio.to_thread(_docker, "rm", "--force", name)
                await process.wait()
    seconds = time.perf_counter() - started
    if process.returncode == DOCKER_FAILED:
        raise SandboxError(f"Docker couldn't run the check: {output}")
    return _result(process.returncode, output, seconds, timeout_s)


async def _run_locally(command: list[str], workspace: Path, timeout_s: float) -> CheckResult:
    if command[0] == "python":
        command = [sys.executable, *command[1:]]
    elif shutil.which("sh") is None:
        command = [os.environ.get("COMSPEC", "cmd.exe"), "/c", command[-1]]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / "work"
        await asyncio.to_thread(shutil.copytree, workspace, copy, symlinks=True)
        # Only what programs need to start. Tokens and keys in the environment stay out.
        keep = ("PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "LANG")
        env = {key: os.environ[key] for key in keep if key in os.environ}
        env |= {key: folder for key in ("HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        started = time.perf_counter()
        process = await asyncio.create_subprocess_exec(
            *command,
            cwd=copy,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        timed_out = False
        try:
            output = await asyncio.wait_for(_read_end(process), timeout_s)
        except TimeoutError:
            timed_out, output = True, ""
        finally:
            if process.returncode is None:
                await asyncio.to_thread(_kill_family, process.pid)
                await process.wait()
        seconds = time.perf_counter() - started
    return _result(KILLED if timed_out else process.returncode, output, seconds, timeout_s)


def _kill_family(pid: int) -> None:
    """Stop a process and everything it started."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, check=False)
    else:
        os.killpg(pid, signal.SIGKILL)


def pack_project(workspace: Path, archive: IO[bytes], compress: bool = False) -> None:
    """Write the project's normal files to a tar archive. Links and devices are left out."""
    size = 0

    def keep(item: tarfile.TarInfo) -> tarfile.TarInfo | None:
        nonlocal size
        if not (item.isfile() or item.isdir()):
            return None
        size += item.size
        if size > MAX_PROJECT_MB * 1024**2:
            raise SandboxError(
                f"The project is bigger than {MAX_PROJECT_MB} MB, the most TOTO checks."
            )
        item.mode = 0o755  # Windows doesn't record which files can be executed
        item.uid = item.gid = 0
        item.uname = item.gname = ""
        return item

    with tarfile.open(fileobj=archive, mode="w:gz" if compress else "w") as tar:
        # Not the folder itself: the user in the container may not change the settings of /work.
        for item in sorted(workspace.iterdir()):
            tar.add(item, arcname=item.name, filter=keep)
    archive.seek(0)


async def _read_end(process: asyncio.subprocess.Process) -> str:
    """Wait for the process and return the end of its output, however much there is."""
    assert process.stdout is not None
    end = bytearray()
    while chunk := await process.stdout.read(READ_SIZE):
        end += chunk
        del end[: -4 * MAX_OUTPUT_CHARS]
    await process.wait()
    return clean_text(end.decode("utf-8", errors="replace"))[-MAX_OUTPUT_CHARS:].strip()


def _result(exit_code: int | None, output: str, seconds: float, timeout_s: float) -> CheckResult:
    if exit_code == KILLED:
        reason = f"Stopped: it ran longer than {timeout_s:g} seconds or used too much memory."
        output = f"{output}\n{reason}".strip()
    return CheckResult(
        passed=exit_code == 0, exit_code=exit_code, output=output, seconds=round(seconds, 2)
    )
