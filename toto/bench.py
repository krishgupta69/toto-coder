"""Measure TOTO against one model doing the whole request alone.

Each task gets a fresh copy of its starter project and is done twice: as a baseline, where the
model does the whole request as one job, and as a TOTO run with planning, several jobs and a
review. Both use the same model, retries and sandbox. Then the task's hidden tests decide.
"""

import asyncio
import contextlib
import ipaddress
import logging
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from toto import __version__, hardware
from toto.config import FeatureSettings, OllamaModel, TotoConfig
from toto.devices import THIS_COMPUTER, Devices
from toto.diffs import Workspace
from toto.git import GitError, git, git_text
from toto.graph import CommandCheck
from toto.models.client import ModelError
from toto.models.manager import make_client
from toto.report import RunReport
from toto.run import run
from toto.sandbox import IMAGE, SandboxMode, run_check

logger = logging.getLogger(__name__)

# "baseline" or a TOTO variant: "toto", or "toto" plus the features switched on, like
# "toto+specialists". Each record lists its variants and what each had switched on.
Mode = str
BASELINE = "baseline"
TOTO = "toto"
MODES: tuple[Mode, ...] = (BASELINE, TOTO)

# -P, -c and --confcutdir: nothing on the branch, such as a file called pytest.py or conftest.py,
# can change how the hidden tests run.
HIDDEN_TESTS = CommandCheck(
    type="command",
    run="python -P -m pytest -q --color=no --tb=short -p no:cacheprovider "
    "-c hidden_tests/pytest.ini --confcutdir=hidden_tests hidden_tests",
)
HIDDEN_SETTINGS = "[pytest]\npythonpath = ..\n"
# The same author and date every time, so a starter project always gets the same commit id.
HISTORY = {
    "GIT_AUTHOR_NAME": "TOTO Benchmark",
    "GIT_AUTHOR_EMAIL": "benchmark@localhost",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_NAME": "TOTO Benchmark",
    "GIT_COMMITTER_EMAIL": "benchmark@localhost",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
}
POWER_SAMPLE_S = 1.0
SLEEP_TICK_S = 1.0
SLEEP_GAP_S = 60.0  # a program that ticks every second and misses a minute was suspended
UNFINISHED = "unfinished.json"
# A stopped benchmark is carried on only if nothing that changes its numbers is different.
SAME_SETUP = ("commit", "models", "ollama_version", "sandbox", "repeat", "tasks", "variants")


class BenchError(ValueError):
    """An unfinished benchmark can't be carried on, or starting again would lose it."""


class ComputerSlept(Exception):
    """The computer slept during a run, so its time and energy mean nothing."""


class Task(BaseModel):
    """A benchmark task from `benchmarks/tasks/<name>/`."""

    name: str
    kind: str
    request: str
    used_in_development: bool = False


class Result(BaseModel):
    """One mode on one task, once. `passed` means the hidden tests passed."""

    task: str
    mode: Mode
    repeat: int
    passed: bool
    toto_passed: bool
    seconds: float
    tokens_in: int
    tokens_out: int
    tokens_by_device: dict[str, int]
    jobs: int
    attempts: int
    cloud_calls: int
    gpu_wh: float | None
    cpu_wh: float | None
    problem: str = ""


class Record(BaseModel):
    """Everything a benchmark run measured, with what it ran on."""

    date: str
    toto_version: str
    commit: str
    hardware: hardware.HardwareReport
    models: dict[str, str]
    ollama_version: str | None
    sandbox: str
    repeat: int
    tasks: list[Task]
    results: list[Result]
    variants: dict[str, FeatureSettings] = {TOTO: FeatureSettings()}
    command: str = ""
    stops: int = 0  # times it was stopped and carried on with --resume

    @property
    def modes(self) -> list[Mode]:
        return [BASELINE, *self.variants]


def feature_variants(base: FeatureSettings) -> dict[str, FeatureSettings]:
    """TOTO with every combination of specialists and the PR agent; other settings as given."""
    variants = {}
    for specialists in (False, True):
        for review in (False, True):
            name = TOTO + "+specialists" * specialists + "+review" * review
            update = {"specialists": specialists, "review": review}
            variants[name] = base.model_copy(update=update)
    return variants


def load_tasks(folder: Path, names: Sequence[str] = ()) -> list[Task]:
    """Read the tasks in `folder`, or only the named ones."""
    found = sorted(path.parent for path in folder.glob("*/request.txt"))
    unknown = set(names) - {path.name for path in found}
    if unknown:
        raise ValueError(f"No such tasks: {', '.join(sorted(unknown))}")
    tasks = []
    for path in found:
        if names and path.name not in names:
            continue
        info_file = path / "task.toml"
        info = tomllib.loads(info_file.read_text(encoding="utf-8")) if info_file.is_file() else {}
        request = (path / "request.txt").read_text(encoding="utf-8").strip()
        tasks.append(Task(name=path.name, request=request, **{"kind": "other"} | info))
    return tasks


def set_up(folder: Path, task: str, destination: Path) -> Path:
    """Copy a task's starter project to `destination` and commit it there."""
    shutil.copytree(folder / task / "repo", destination)
    git(destination, "init", "--quiet", "--initial-branch=main")
    git(destination, "add", "--all")
    git(destination, "commit", "--quiet", "--message=Starter project", env=HISTORY)
    return destination


async def run_hidden_tests(
    folder: Path, task: str, repo: Path, branch: str, mode: SandboxMode
) -> bool:
    """Run a task's hidden tests on a finished branch, in the sandbox."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        project = Path(temp) / "project"
        project.mkdir()
        workspace = Workspace(repo, f"hidden-tests-{os.urandom(3).hex()}")
        try:
            workspace.export(branch, project)
        finally:
            workspace.close(keep_branch=False)
        # Copied in last, so nothing on the branch can replace them.
        shutil.rmtree(project / "hidden_tests", ignore_errors=True)
        shutil.copytree(folder / task / "hidden_tests", project / "hidden_tests")
        (project / "hidden_tests" / "pytest.ini").write_text(HIDDEN_SETTINGS, encoding="utf-8")
        result = await run_check(HIDDEN_TESTS, project, [], mode)
    if not result.passed:
        logger.info("Hidden tests failed for %s:\n%s", task, result.output)
    return result.passed


async def bench(
    config: TotoConfig,
    folder: Path,
    tasks: list[Task],
    repeat: int,
    on_progress: Callable[[str], None] = lambda line: None,
    devices: bool = False,
    variants: dict[str, FeatureSettings] | None = None,
    command: str = "",
    keep: Path | None = None,
    resume: bool = False,
) -> Record:
    """Run every task as the baseline and as each TOTO variant, `repeat` times.

    The variants default to TOTO with the features in `config`. With `devices`, paired devices
    take jobs too. With `keep`, every finished run is saved there at once, and `resume` carries
    on the benchmark saved there instead of starting again.
    """
    record = Record(
        date=f"{datetime.now():%Y-%m-%d}",
        toto_version=__version__,
        commit=_commit(),
        hardware=hardware.scan(),
        models=_model_ids(config),
        ollama_version=_ollama_version(config.base_url),
        sandbox=f"{config.sandbox} ({IMAGE})" if config.sandbox == "docker" else config.sandbox,
        repeat=repeat,
        tasks=tasks,
        results=[],
        variants=variants or {TOTO: config.features},
        command=command or f"uv run toto bench --repeat {repeat}",
    )
    if keep is not None:
        record = _carry_on(record, keep, on_progress) if resume else _start(record, keep)
    await _warm_up(config)
    async with _network(config, devices, on_progress) as network:
        await _run_all(config, folder, tasks, repeat, on_progress, record, network, keep)
    return record


def _start(record: Record, keep: Path) -> Record:
    if keep.exists():
        raise BenchError(
            f"An unfinished benchmark is saved in {keep}. Carry it on with --resume, "
            "or delete that file to start again."
        )
    _keep(record, keep)
    return record


def _carry_on(fresh: Record, keep: Path, on_progress: Callable[[str], None]) -> Record:
    """The saved record, if it was measured the same way as this run would be."""
    try:
        saved = Record.model_validate_json(keep.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise BenchError(f"There's no unfinished benchmark in {keep} to carry on.") from error
    except ValueError as error:
        raise BenchError(f"The unfinished benchmark in {keep} can't be read: {error}") from error
    different = [name for name in SAME_SETUP if getattr(saved, name) != getattr(fresh, name)]
    if different:
        raise BenchError(
            f"The unfinished benchmark in {keep} has a different {', '.join(different)}, so "
            "its numbers can't be mixed with this run's. Delete that file to start again."
        )
    total = len(saved.tasks) * len(saved.modes) * saved.repeat
    on_progress(f"Carrying on: {len(saved.results)} of {total} runs were already done.")
    return saved.model_copy(update={"stops": saved.stops + 1})


def _keep(record: Record, keep: Path) -> None:
    """Save the record so far. Written to a new file first, so a crash never leaves half of it."""
    keep.parent.mkdir(parents=True, exist_ok=True)
    partial = keep.with_name(keep.name + ".part")
    partial.write_text(record.model_dump_json(indent=1), encoding="utf-8")
    partial.replace(keep)


@contextlib.asynccontextmanager
async def _network(
    config: TotoConfig, wanted: bool, on_progress: Callable[[str], None]
) -> AsyncIterator[Devices | None]:
    """Paired devices for the whole benchmark, or None to use this computer alone."""
    if not wanted:
        yield None
        return
    from toto.net.commands import devices_up  # noqa: PLC0415 - only loaded when it's used

    worker = make_client(config, "worker" if "worker" in config.models else "planner")
    async with devices_up(config, worker, 2, on_progress) as running:
        yield running.devices


async def _run_all(
    config: TotoConfig,
    folder: Path,
    tasks: list[Task],
    repeat: int,
    on_progress: Callable[[str], None],
    record: Record,
    network: Devices | None,
    keep: Path | None = None,
) -> None:
    modes = record.modes
    done = {(result.task, result.mode, result.repeat) for result in record.results}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        for number in range(1, repeat + 1):
            for task in tasks:
                # Taking turns going first, so neither mode always gets a warm model.
                for mode in modes if number % 2 else reversed(modes):
                    if (task.name, mode, number) in done:
                        continue
                    place = Path(temp) / f"{task.name}-{mode}-{number}"
                    on_progress(f"{task.name} ({mode}, run {number} of {repeat})...")
                    features = record.variants.get(mode, FeatureSettings())  # baseline: none
                    run_config = config.model_copy(update={"features": features})
                    result = await _measure_awake(
                        run_config, folder, task, mode, number, place, network, on_progress
                    )
                    record.results.append(result)
                    if keep is not None:
                        _keep(record, keep)
                    verdict = "passed" if result.passed else "failed"
                    on_progress(f"  hidden tests {verdict} in {result.seconds:.0f} s")


async def _warm_up(config: TotoConfig) -> None:
    """Load every model before timing anything, so the first run doesn't pay for loading it."""
    for role in config.models:
        try:
            client = make_client(config, role)
            await client.chat([{"role": "user", "content": "Hi"}], max_tokens=16, temperature=0)
        except ModelError as error:
            logger.warning("Couldn't load the %s model before starting: %s", role, error)


async def _measure_awake(
    config: TotoConfig,
    folder: Path,
    task: Task,
    mode: Mode,
    number: int,
    place: Path,
    network: Devices | None,
    on_progress: Callable[[str], None],
) -> Result:
    """One measurement, started again if the computer slept, whether the run passed or not."""
    tries = 1
    while True:
        repo = set_up(folder, task.name, place if tries == 1 else Path(f"{place}-{tries}"))
        try:
            return await _measure(config, folder, task, mode, number, repo, network)
        except ComputerSlept as error:
            on_progress(f"  {error}, so this run is measured again")
            tries += 1


async def _measure(
    config: TotoConfig,
    folder: Path,
    task: Task,
    mode: Mode,
    number: int,
    repo: Path,
    network: Devices | None = None,
) -> Result:
    options: dict[str, Any] = {"devices": network, "parallel": 32} if network else {}
    with count_cloud_calls() as calls, PowerMeter() as gpu, CpuEnergy() as cpu, SleepWatch():
        started = time.perf_counter()
        report = await run(task.request, repo, config, single_job=mode == BASELINE, **options)
        seconds = time.perf_counter() - started
    passed = False
    if report.branch:
        passed = await run_hidden_tests(folder, task.name, repo, report.branch, config.sandbox)
    attempts = [attempt for job in report.jobs for attempt in job.attempts]
    tokens_in = report.planner_tokens_in + sum(a.tokens_in for a in attempts)
    tokens_out = report.planner_tokens_out + sum(a.tokens_out for a in attempts)
    return Result(
        task=task.name,
        mode=mode,
        repeat=number,
        passed=passed,
        toto_passed=report.passed,
        seconds=round(seconds, 1),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        tokens_by_device=_tokens_by_device(report),
        jobs=len(report.jobs),
        attempts=len(attempts),
        cloud_calls=len(calls),
        gpu_wh=gpu.watt_hours,
        cpu_wh=cpu.watt_hours,
        problem=report.problem[:500],
    )


def _tokens_by_device(report: RunReport) -> dict[str, int]:
    """Planning and reviews happen here; each try at a job counts for the device that made it."""
    counts = {THIS_COMPUTER: report.planner_tokens_in + report.planner_tokens_out}
    for attempt in (attempt for job in report.jobs for attempt in job.attempts):
        counts[attempt.device] = counts.get(attempt.device, 0) + attempt.tokens_in
        counts[attempt.device] += attempt.tokens_out
    return counts


# Cloud calls


_LISTENERS: list[list[str]] = []


def _on_audit_event(event: str, args: tuple[Any, ...]) -> None:
    if event != "socket.connect" or not _LISTENERS:
        return
    address = args[1]
    if isinstance(address, tuple) and not _is_local(str(address[0])):
        for listener in _LISTENERS:
            listener.append(str(address[0]))


def _is_local(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return host == "localhost"
    return address.is_loopback or address.is_private or address.is_link_local


@contextmanager
def count_cloud_calls() -> Iterator[list[str]]:
    """Collect every connection this process opens to an address outside this network.

    It uses Python's audit hooks, which see every socket connection, not only the ones made
    through TOTO's own clients. Programs TOTO starts, such as git and docker, aren't covered.
    """
    if not getattr(sys, "_toto_audit_hook", False):
        sys.addaudithook(_on_audit_event)
        sys._toto_audit_hook = True  # type: ignore[attr-defined]
    calls: list[str] = []
    _LISTENERS.append(calls)
    try:
        yield calls
    finally:
        _LISTENERS.remove(calls)


# Energy


class SleepWatch:
    """Raises ComputerSlept at the end of the block if the computer slept during it.

    A sleeping computer runs nothing, so a thread that looks at the clock every second sees a jump.
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._longest = 0.0

    def __enter__(self) -> "SleepWatch":
        self._thread.start()
        return self

    def __exit__(self, kind: object, *rest: object) -> None:
        self._stop.set()
        self._thread.join()
        if kind is None and self._longest > SLEEP_GAP_S:
            raise ComputerSlept(f"The computer slept for {self._longest / 60:.0f} minutes")

    def _watch(self) -> None:
        last = self._clock()
        stopped = False
        while not stopped:
            stopped = self._stop.wait(SLEEP_TICK_S)
            now = self._clock()
            self._longest = max(self._longest, now - last)
            last = now


class PowerMeter:
    """Add up the GPU's energy from `nvidia-smi` power readings, once a second."""

    def __init__(self) -> None:
        self.watt_hours: float | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._joules = 0.0
        self._working = False

    def __enter__(self) -> "PowerMeter":
        self._working = _gpu_watts() is not None
        if self._working:
            self._thread.start()
        return self

    def __exit__(self, *error: object) -> None:
        if self._working:
            self._stop.set()
            self._thread.join()
            self.watt_hours = round(self._joules / 3600, 3)

    def _sample(self) -> None:
        last = time.perf_counter()
        while not self._stop.wait(POWER_SAMPLE_S):
            watts = _gpu_watts() or 0.0
            now = time.perf_counter()
            self._joules += watts * (now - last)
            last = now


def _gpu_watts() -> float | None:
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=power.draw", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout
        return sum(float(line) for line in output.split())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


class CpuEnergy:
    """CPU energy from Linux RAPL counters, where the system lets us read them."""

    FILE = Path("/sys/class/powercap/intel-rapl:0/energy_uj")

    def __init__(self) -> None:
        self.watt_hours: float | None = None
        self._start: int | None = None

    def __enter__(self) -> "CpuEnergy":
        self._start = self._read()
        return self

    def __exit__(self, *error: object) -> None:
        end = self._read()
        if self._start is not None and end is not None and end >= self._start:
            self.watt_hours = round((end - self._start) / 3.6e9, 3)

    def _read(self) -> int | None:
        try:
            return int(self.FILE.read_text())
        except (OSError, ValueError):
            return None


# What it ran on


def _commit() -> str:
    try:
        return git_text(Path.cwd(), "rev-parse", "--short", "HEAD")
    except GitError:
        return "unknown"


def _model_ids(config: TotoConfig) -> dict[str, str]:
    """Each model with Ollama's id for its exact files, or the GGUF's hash."""
    try:
        tags = httpx.get(f"{config.base_url}/api/tags", timeout=5, trust_env=False).json()
        digests = {model["name"]: model["digest"][:12] for model in tags["models"]}
    except (httpx.HTTPError, ValueError, KeyError):
        digests = {}
    ids = {}
    for role, entry in config.models.items():
        if isinstance(entry, OllamaModel):
            name = entry.model if ":" in entry.model else f"{entry.model}:latest"
            settings = f"{entry.context} context, thinking {'on' if entry.thinking else 'off'}"
            ids[role] = f"{entry.model} (Ollama id {digests.get(name, 'unknown')}, {settings})"
        else:
            ids[role] = f"{entry.repo}/{entry.file} (sha256 {entry.sha256[:12]})"
    return ids


def _ollama_version(base_url: str) -> str | None:
    try:
        return httpx.get(f"{base_url}/api/version", timeout=5, trust_env=False).json()["version"]
    except (httpx.HTTPError, ValueError, KeyError):
        return None


# The report


def render_results(record: Record) -> str:
    """Write RESULTS.md from a record. Everything in it comes from the numbers."""
    tasks = {task.name: task for task in record.tasks}
    modes = record.modes
    by_mode = {mode: [r for r in record.results if r.mode == mode] for mode in modes}
    unseen = {name for name, task in tasks.items() if not task.used_in_development}
    # Tasks used while developing the prompts flatter TOTO, so the rest get their own line.
    split = 0 < len(unseen) < len(tasks)
    on_unseen = {mode: [r for r in by_mode[mode] if r.task in unseen] for mode in modes}
    hw = record.hardware
    gpus = ", ".join(f"{gpu.name} ({gpu.vram_gb} GB)" for gpu in hw.gpus) or "no GPU"
    lines = [
        "# Results",
        "",
        f"Measured on {record.date} with `{record.command}`, which also writes this file. "
        "Raw numbers are in `.toto/bench/`.",
        "",
        "**Baseline:** the model plans, then does the whole request as one job. **TOTO:** the "
        "plan's jobs run separately, then everything is checked together and reviewed. Both use "
        "the same model, the same three tries per job and the same sandbox. A run counts as "
        "passed only if the task's hidden tests pass.",
        "",
        "## Setup",
        "",
        f"- Computer: {hw.os}, {hw.cpu_name} ({hw.cpu_cores} logical cores), {hw.ram_gb} GB "
        f"RAM, {gpus}",
        *(f"- Model for {role}: {model}" for role, model in record.models.items()),
        f"- Ollama {record.ollama_version or 'version unknown'}, sandbox: {record.sandbox}",
        f"- TOTO {record.toto_version} at commit `{record.commit}`",
        *(
            [
                f"- Stopped and carried on with `--resume` {_times(record.stops)}; runs "
                "finished before a stop were kept, the one in progress was run again"
            ]
            if record.stops
            else []
        ),
        *(
            f"- {_label(mode)}: {_switched_on(features)}"
            for mode, features in record.variants.items()
        ),
        "",
        "## Summary",
        "",
        "| | " + " | ".join(_label(mode) for mode in modes) + " |",
        "|---" * (len(modes) + 1) + "|",
        _row("Hidden tests passed", by_mode, _pass_rate),
        *([_row("Passed, unseen tasks only", on_unseen, _pass_rate)] if split else []),
        _row("Median time", by_mode, lambda rs: f"{_median([r.seconds for r in rs]):.0f} s"),
        _row("Median tokens", by_mode, lambda rs: f"{_median([_tokens(r) for r in rs]):,.0f}"),
        _row("Jobs per run", by_mode, lambda rs: f"{_mean([r.jobs for r in rs]):.1f}"),
        _row("Tries per job", by_mode, _tries_per_job),
        _row("Cloud calls by TOTO", by_mode, lambda rs: str(sum(r.cloud_calls for r in rs))),
        _row("GPU energy per run", by_mode, lambda rs: _energy([r.gpu_wh for r in rs])),
        _row("CPU energy per run", by_mode, lambda rs: _energy([r.cpu_wh for r in rs])),
        "",
        "## Per task",
        "",
        *_task_table(tasks, modes, by_mode),
    ]
    if any(task.used_in_development for task in tasks.values()):
        lines += ["", "\\* Used while the prompts were being developed, so not unseen."]
    findings = _findings(by_mode, on_unseen if split else None)
    lines += ["", "## What this shows", "", *findings, ""]
    return "\n".join(lines)


def _task_table(
    tasks: dict[str, Task], modes: list[Mode], by_mode: dict[Mode, list[Result]]
) -> list[str]:
    """Pass rates per task, with times when there are only two modes to compare."""
    with_times = len(modes) == 2
    header = [f"{_label(mode)} passed" for mode in modes]
    if with_times:
        header += [f"{_label(mode)} time" for mode in modes]
    lines = [
        f"| Task | Kind | {' | '.join(header)} |",
        "|---" * (len(header) + 2) + "|",
    ]
    for name, task in tasks.items():
        runs = {mode: [r for r in by_mode[mode] if r.task == name] for mode in modes}
        cells = [_pass_rate(runs[mode]) for mode in modes]
        if with_times:
            cells += [f"{_median([r.seconds for r in runs[mode]]):.0f} s" for mode in modes]
        mark = " *" if task.used_in_development else ""
        lines.append(f"| {name}{mark} | {task.kind} | {' | '.join(cells)} |")
    return lines


def _label(mode: Mode) -> str:
    """ "toto+specialists+review" -> "TOTO + specialists + review"."""
    first, *rest = mode.split("+")
    return " + ".join([{"baseline": "Baseline", "toto": "TOTO"}.get(first, first), *rest])


def _switched_on(features: FeatureSettings) -> str:
    on = [name for name, value in features.model_dump().items() if value]
    return "with " + ", ".join(on) if on else "no extra features"


def _findings(
    by_mode: dict[Mode, list[Result]], on_unseen: dict[Mode, list[Result]] | None = None
) -> list[str]:
    """Plain statements about the numbers, never more than they show."""
    base, toto = by_mode["baseline"], by_mode["toto"]
    if not base or not toto:
        return ["- Only one mode ran, so there is nothing to compare."]
    passed = {mode: sum(r.passed for r in by_mode[mode]) for mode in MODES}
    extra = [mode for mode in by_mode if mode not in MODES]
    if passed["toto"] > passed["baseline"]:
        verdict = f"TOTO passed {passed['toto'] - passed['baseline']} more runs than the baseline"
    elif passed["toto"] < passed["baseline"]:
        verdict = f"The baseline passed {passed['baseline'] - passed['toto']} more runs than TOTO"
    else:
        verdict = "TOTO and the baseline passed the same number of runs"
    time_ratio = _median([r.seconds for r in toto]) / max(_median([r.seconds for r in base]), 1)
    findings = [
        f"- {verdict}, out of {len(base)} each.",
        f"- TOTO's median run took {time_ratio:.1f} times as long as the baseline's.",
    ]
    wins = sorted({r.task for r in toto if r.passed} - {r.task for r in base if r.passed})
    losses = sorted({r.task for r in base if r.passed} - {r.task for r in toto if r.passed})
    if on_unseen and on_unseen["baseline"]:
        count = len({r.task for r in on_unseen["baseline"]})
        findings.append(
            f"- On the {count} tasks not used while developing the prompts, the baseline "
            f"passed {sum(r.passed for r in on_unseen['baseline'])} of "
            f"{len(on_unseen['baseline'])} runs and TOTO {sum(r.passed for r in on_unseen['toto'])}"
            f" of {len(on_unseen['toto'])}."
        )
    if wins:
        findings.append(f"- Only TOTO ever passed: {', '.join(wins)}.")
    if losses:
        findings.append(f"- Only the baseline ever passed: {', '.join(losses)}.")
    findings += [_variant_finding(mode, by_mode, on_unseen) for mode in extra]
    calls = sum(r.cloud_calls for results in by_mode.values() for r in results)
    findings.append(
        "- TOTO connected to nothing outside this computer and its network. (Measured in TOTO's "
        "own process. Ollama is a separate program that looks for its own updates.)"
        if not calls
        else f"- {calls} connections went outside this network. That is a bug."
    )
    repeats = max(r.repeat for r in base)
    times = "once" if repeats == 1 else f"{repeats} times"
    findings.append(
        f"- Each mode ran every task {times}. Small models vary from run to run, so a "
        "difference of one or two runs can be chance."
    )
    return findings


def _variant_finding(
    mode: Mode, by_mode: dict[Mode, list[Result]], on_unseen: dict[Mode, list[Result]] | None
) -> str:
    """How a TOTO variant did next to plain TOTO, which has none of the extra features."""
    runs, plain = by_mode[mode], by_mode[TOTO]
    line = (
        f"- {_label(mode)} passed {sum(r.passed for r in runs)} of {len(runs)} runs, against "
        f"{sum(r.passed for r in plain)} for plain TOTO"
    )
    if on_unseen and on_unseen.get(mode):
        line += (
            f" ({sum(r.passed for r in on_unseen[mode])} against "
            f"{sum(r.passed for r in on_unseen[TOTO])} on the unseen tasks)"
        )
    ratio = _median([r.seconds for r in runs]) / max(_median([r.seconds for r in plain]), 1)
    return f"{line}. Its median run took {ratio:.1f} times as long."


def _times(count: int) -> str:
    return "once" if count == 1 else f"{count} times"


def _row(label: str, by_mode: dict[Mode, list[Result]], show: Callable[[list[Result]], str]) -> str:
    return f"| {label} | {' | '.join(show(results) for results in by_mode.values())} |"


def _pass_rate(results: list[Result]) -> str:
    if not results:
        return "-"
    passed = sum(r.passed for r in results)
    return f"{passed}/{len(results)} ({passed / len(results):.0%})"


def _tries_per_job(results: list[Result]) -> str:
    jobs = sum(r.jobs for r in results)
    return f"{sum(r.attempts for r in results) / jobs:.2f}" if jobs else "-"


def _tokens(result: Result) -> int:
    return result.tokens_in + result.tokens_out


def _median(values: list[float]) -> float:
    return statistics.median(values) if values else 0.0


def _mean(values: list[float]) -> float:
    return statistics.fmean(values) if values else 0.0


def _energy(values: list[float | None]) -> str:
    known = [value for value in values if value is not None]
    return f"{_mean(known):.2f} Wh" if known and len(known) == len(values) else "n/a"


def save(record: Record, folder: Path) -> Path:
    """Keep the raw numbers next to the run's other data."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(record.model_dump_json(indent=1), encoding="utf-8")
    return path


def run_bench(
    config: TotoConfig,
    folder: Path,
    names: Sequence[str],
    repeat: int,
    on_progress: Callable[[str], None],
    devices: bool = False,
    variants: dict[str, FeatureSettings] | None = None,
    command: str = "",
    keep: Path | None = None,
    resume: bool = False,
) -> Record:
    """Run the benchmark from synchronous code, such as the command line."""
    tasks = load_tasks(folder, names)
    work = bench(
        config, folder, tasks, repeat, on_progress, devices, variants, command, keep, resume
    )
    return asyncio.run(work)
