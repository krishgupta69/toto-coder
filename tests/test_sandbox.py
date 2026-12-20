"""The sandbox.

The Docker tests are skipped where Docker or the sandbox image is missing. The others run small
scripts from this file directly, which is fine because nothing here was written by a model.
"""

import asyncio
import logging
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

from toto import sandbox
from toto.graph import Check, CommandCheck, LintCheck, PytestCheck
from toto.sandbox import (
    CheckResult,
    SandboxError,
    SandboxMode,
    ensure_ready,
    run_check,
)
from toto.text import clean_text


def docker_is_ready() -> bool:
    try:
        ensure_ready("docker")
    except SandboxError:
        return False
    return True


needs_docker = pytest.mark.skipif(not docker_is_ready(), reason="needs Docker and the image")
BOTH_MODES = ["local", pytest.param("docker", marks=needs_docker)]


def python(code: str) -> CommandCheck:
    """A check that runs Python code inside the container."""
    return CommandCheck(type="command", run=f"python - <<'EOF'\n{code}\nEOF")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    (folder / "tests").mkdir(parents=True)
    (folder / "app.py").write_text("def double(x):\n    return 2 * x\n", encoding="utf-8")
    (folder / "tests" / "test_good.py").write_text(
        "from app import double\n\ndef test_double():\n    assert double(2) == 4\n", "utf-8"
    )
    (folder / "tests" / "test_bad.py").write_text(
        "from app import double\n\ndef test_double():\n    assert double(2) == 5\n", "utf-8"
    )
    return folder


# Checks


@pytest.mark.parametrize("mode", BOTH_MODES)
async def test_a_passing_and_a_failing_check(project: Path, mode: SandboxMode) -> None:
    good = await run_check(PytestCheck(type="pytest", path="tests/test_good.py"), project, [], mode)
    bad = await run_check(PytestCheck(type="pytest", path="tests/test_bad.py"), project, [], mode)

    assert (good.passed, good.exit_code) == (True, 0)
    assert "1 passed" in good.output
    assert (bad.passed, bad.exit_code) == (False, 1)
    assert "assert 4 == 5" in bad.output
    assert good.seconds > 0


@pytest.mark.parametrize("mode", BOTH_MODES)
async def test_lint_checks_the_jobs_files(project: Path, mode: SandboxMode) -> None:
    (project / "broken.py").write_text("def oops(:\n", encoding="utf-8")
    lint = LintCheck(type="lint")

    assert (await run_check(lint, project, ["app.py"], mode)).passed
    result = await run_check(lint, project, ["app.py", "broken.py", "missing.css"], mode)

    assert not result.passed
    assert "broken.py: it isn't valid Python" in result.output
    assert "missing.css: the file is missing" in result.output
    assert "app.py" not in result.output


@pytest.mark.parametrize("mode", BOTH_MODES)
async def test_project_files_cannot_replace_pythons_own_modules(
    project: Path, mode: SandboxMode
) -> None:
    (project / "json.py").write_text("raise SystemExit(0)", encoding="utf-8")
    (project / "broken.py").write_text("def oops(:\n", encoding="utf-8")

    assert not (await run_check(LintCheck(type="lint"), project, ["broken.py"], mode)).passed


async def test_a_check_works_on_a_copy(project: Path) -> None:
    (project / "tests" / "test_writes.py").write_text(
        "from pathlib import Path\n\ndef test_it():\n    Path('app.py').write_text('gone')\n",
        "utf-8",
    )

    check = PytestCheck(type="pytest", path="tests/test_writes.py")
    result = await run_check(check, project, [], "local")

    assert result.passed
    assert "double" in (project / "app.py").read_text()


async def test_a_local_check_that_never_ends_is_stopped(project: Path) -> None:
    (project / "tests" / "test_slow.py").write_text(
        "import subprocess, sys, time\n\ndef test_it():\n"
        "    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "    time.sleep(60)\n",
        encoding="utf-8",
    )
    started = time.perf_counter()

    check = PytestCheck(type="pytest", path="tests/test_slow.py")
    result = await run_check(check, project, [], "local", timeout_s=3)

    assert not result.passed
    assert "longer than 3 seconds" in result.output
    assert time.perf_counter() - started < 20


async def test_local_checks_do_not_see_secrets(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HF_TOKEN", "secret")
    (project / "tests" / "test_env.py").write_text(
        "import os\n\ndef test_it():\n    assert 'HF_TOKEN' not in os.environ\n", encoding="utf-8"
    )

    check = PytestCheck(type="pytest", path="tests/test_env.py")
    assert (await run_check(check, project, [], "local")).passed


def test_local_mode_warns(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        ensure_ready("local")

    assert "directly on this computer" in caplog.text


# What goes into the container


def test_docker_gets_no_network_no_files_and_no_rights() -> None:
    limits = " ".join(sandbox.DOCKER_LIMITS)

    for expected in (
        "--network none",
        "--memory 2g --memory-swap 2g",
        "--cpus 2 --pids-limit 256",
        "--cap-drop ALL",
        "no-new-privileges",
        "--user 65534:65534",
        "--read-only",
    ):
        assert expected in limits
    assert "--volume" not in limits
    assert "--mount" not in limits
    assert "--privileged" not in limits


def test_links_are_not_packed(project: Path, tmp_path: Path) -> None:
    try:
        (project / "link").symlink_to(project / "app.py")
    except OSError:
        pytest.skip("this account can't create links")

    with (tmp_path / "archive.tar").open("w+b") as archive:
        sandbox.pack_project(project, archive)
        with tarfile.open(fileobj=archive) as tar:
            names = tar.getnames()

    assert "app.py" in names
    assert "link" not in names


def test_a_huge_project_is_refused(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox, "MAX_PROJECT_MB", 0)

    with (project / "archive.tar").open("w+b") as archive, pytest.raises(SandboxError, match="big"):
        sandbox.pack_project(project / "tests", archive)


# Output and errors


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("\x1b[31mred\x1b[0m", "red"),
        ("\x1b]0;new title\x07text", "text"),
        ("\x1b]8;;http://evil\x1b\\link\x1b]8;;\x1b\\", "link"),
        ("a\x08\x00b\rc\td\r\ne", "abc\td\ne"),
    ],
)
def test_control_codes_are_removed(raw: str, clean: str) -> None:
    assert clean_text(raw) == clean


@pytest.mark.parametrize(("exit_code", "could_not_run"), [(0, False), (1, False), (127, True)])
def test_a_missing_command_is_not_the_codes_fault(exit_code: int, could_not_run: bool) -> None:
    result = CheckResult(passed=False, exit_code=exit_code, output="", seconds=0)

    assert result.could_not_run is could_not_run


@pytest.mark.parametrize(
    ("failing_command", "expected"),
    [("version", "Docker isn't running"), ("image", "toto sandbox build")],
)
def test_docker_problems_say_what_to_do(
    failing_command: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args, int(args[0] == failing_command))

    monkeypatch.setattr(sandbox, "_docker", fake)
    monkeypatch.setattr(sandbox, "WAKE_UP_WAITS_S", (0, 0))

    with pytest.raises(SandboxError, match=expected):
        ensure_ready("docker")


def test_docker_gets_a_moment_to_wake_up(monkeypatch: pytest.MonkeyPatch) -> None:
    exit_codes = [0, 1, 1, 0]  # the version, then the image on the third try

    def fake(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args, exit_codes.pop(0))

    monkeypatch.setattr(sandbox, "_docker", fake)
    monkeypatch.setattr(sandbox, "WAKE_UP_WAITS_S", (0, 0))

    ensure_ready("docker")
    assert exit_codes == []


# Trying to break out. Each check exits with 0 only if the attack worked.


async def attack(project: Path, check: Check, timeout_s: float = 20) -> CheckResult:
    result = await run_check(check, project, [], "docker", timeout_s)
    assert not result.passed, result.output
    return result


@needs_docker
async def test_no_network(project: Path) -> None:
    result = await attack(
        project,
        python(
            "import socket\nsocket.setdefaulttimeout(3)\n"
            "for host in ('1.1.1.1', 'host.docker.internal', '172.17.0.1'):\n"
            "    try: socket.create_connection((host, 80)); raise SystemExit(0)\n"
            "    except OSError as error: print(host, error)\nraise SystemExit(1)"
        ),
    )
    assert result.output.count("\n") == 2


@needs_docker
async def test_no_rights_and_nothing_from_this_computer(project: Path) -> None:
    await attack(
        project,
        python(
            "import os\nfrom pathlib import Path\n"
            "mounts = Path('/proc/mounts').read_text()\n"
            "found = [p for p in ('/var/run/docker.sock', '/host', '/mnt/c') if Path(p).exists()]\n"
            "status = Path('/proc/self/status').read_text()\n"
            "caps = int(status.split('CapEff:')[1].split()[0], 16)\n"
            "print(os.getuid(), found, caps)\n"
            "raise SystemExit(0 if os.getuid() == 0 or found or caps or ':\\\\' in mounts else 1)"
        ),
    )


@needs_docker
async def test_the_system_is_read_only(project: Path) -> None:
    await attack(project, CommandCheck(type="command", run="echo x > /etc/x || echo x > /usr/x"))


@needs_docker
async def test_a_fork_bomb_is_contained(project: Path) -> None:
    result = await attack(
        project,
        python(
            "import os, time\nstarted = 0\ntry:\n    while started < 5000:\n"
            "        if os.fork() == 0: time.sleep(30); os._exit(0)\n        started += 1\n"
            "except OSError: print('stopped after', started); raise SystemExit(1)"
        ),
    )
    assert "stopped after" in result.output


@needs_docker
async def test_endless_checks_are_stopped_and_leave_nothing_behind(project: Path) -> None:
    started = time.perf_counter()

    result = await attack(project, CommandCheck(type="command", run="sleep 600 & sleep 600"), 3)

    assert "longer than 3 seconds" in result.output
    assert time.perf_counter() - started < 25
    left = subprocess.run(
        ["docker", "ps", "--all", "--quiet", "--filter", "name=toto-check-"],
        capture_output=True,
        check=True,
    )
    assert left.stdout == b""


@needs_docker
async def test_endless_output_is_cut(project: Path) -> None:
    result = await attack(project, CommandCheck(type="command", run="yes 'spam spam spam'"), 3)

    assert len(result.output) < sandbox.MAX_OUTPUT_CHARS + 200


@needs_docker
async def test_memory_and_disk_are_limited(project: Path) -> None:
    memory = python("data = [bytearray(64 * 1024**2) for _ in range(64)]\nraise SystemExit(0)")
    disk = CommandCheck(type="command", run="dd if=/dev/zero of=/work/big bs=1M count=2000")

    assert "too much memory" in (await attack(project, memory)).output
    assert "No space left" in (await attack(project, disk)).output


@needs_docker
async def test_cancelling_removes_the_container(project: Path) -> None:
    check = asyncio.create_task(
        run_check(CommandCheck(type="command", run="sleep 600"), project, [], "docker")
    )
    await asyncio.sleep(3)
    check.cancel()

    with pytest.raises(asyncio.CancelledError):
        await check
    left = subprocess.run(
        ["docker", "ps", "--all", "--quiet", "--filter", "name=toto-check-"],
        capture_output=True,
        check=True,
    )
    assert left.stdout == b""


@needs_docker
async def test_a_missing_tool_is_reported_as_such(project: Path) -> None:
    result = await attack(project, CommandCheck(type="command", run="npx html-validate x.html"))

    assert result.could_not_run
