"""The `toto` command."""

import asyncio
import io
import logging
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from toto import bench, hardware, sandbox
from toto.config import ConfigError, TotoConfig, load_config
from toto.context import ContextError
from toto.git import GitError
from toto.models.manager import BYTES_PER_GB, ModelInfo, ModelManager, ModelManagerError
from toto.net import commands
from toto.net.coordinator import NetworkError, device_name
from toto.net.discovery import Found
from toto.net.protocol import ROLES, DeviceView
from toto.run import run
from toto.sandbox import SandboxError
from toto.text import clean_text

app = typer.Typer(
    help="TOTO Coder: small local AI models that write code together on the devices you own.",
    no_args_is_help=True,
    add_completion=False,
)

models_app = typer.Typer(help="List, download and delete local models.", no_args_is_help=True)
app.add_typer(models_app, name="models")
sandbox_app = typer.Typer(help="Set up the sandbox that checks run in.", no_args_is_help=True)
app.add_typer(sandbox_app, name="sandbox")


class OnOff(StrEnum):
    on = "on"
    off = "off"


devices_app = typer.Typer(help="Show or remove the devices paired with this computer.")
app.add_typer(devices_app, name="devices")

NETWORK_ERRORS = (NetworkError, ContextError, GitError, ModelManagerError, SandboxError)
BENCH_DATA = Path(".toto/bench")


@app.callback()
def main() -> None:
    """Set up logging for every command."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    # This library prints its own messages, so passing them on would show them twice.
    logging.getLogger("huggingface_hub").propagate = False
    for stream in (sys.stdout, sys.stderr):
        # Model output can have characters that an older Windows terminal can't show.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")


@app.command()
def scan(
    json_output: Annotated[
        bool, typer.Option("--json", help="Print the raw report as JSON.")
    ] = False,
) -> None:
    """Show this device's hardware and the role and model size that suit it."""
    report = hardware.scan(_load_config().cache_dir)
    typer.echo(report.model_dump_json(indent=2) if json_output else format_report(report))


@app.command("run")
def run_request(
    request: Annotated[str, typer.Argument(help="What to build, in your own words.")],
    repo: Annotated[
        Path, typer.Option(help="The project to work on. Must be a git repo.")
    ] = Path(),
    parallel: Annotated[
        int, typer.Option(min=1, help="Most jobs this computer does at the same time.")
    ] = 2,
    devices: Annotated[
        bool, typer.Option(help="Share the jobs with paired devices running `toto worker`.")
    ] = False,
) -> None:
    """Build a coding request. The result is a new branch; your own files aren't touched."""
    config = _load_config()
    try:
        if devices:
            work = commands.run_with_devices(request, repo, config, parallel, typer.echo)
        else:
            work = run(request, repo, config, parallel=parallel, on_progress=typer.echo)
        report = asyncio.run(work)
    except NETWORK_ERRORS as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"\n{'Done' if report.passed else 'Failed'} in {report.seconds:.0f} s")
    if report.problem:
        typer.echo(clean_text(report.problem))
    if report.branch:
        typer.echo(f"Branch: {report.branch}")
        typer.echo(f"Read it before you use it: git diff HEAD...{report.branch}")
    typer.echo(f"Report: {report.path}")
    if not report.passed:
        raise typer.Exit(code=1)


@app.command("bench")
def bench_command(
    tasks: Annotated[
        str, typer.Option(help="Only these tasks, separated by commas. Default: all of them.")
    ] = "",
    repeat: Annotated[int, typer.Option(min=1, help="Times to run each task in each mode.")] = 1,
    tasks_dir: Annotated[Path, typer.Option(help="Where the tasks are.")] = Path(
        "benchmarks/tasks"
    ),
    results: Annotated[
        Path, typer.Option(help="The report to write, after a run of all tasks.")
    ] = Path("docs/RESULTS.md"),
    devices: Annotated[
        bool, typer.Option(help="Share the jobs with paired devices running `toto worker`.")
    ] = False,
    specialists: Annotated[
        OnOff | None, typer.Option(help="Specialist profiles for TOTO. Default: from toto.toml.")
    ] = None,
    review: Annotated[
        OnOff | None, typer.Option(help="The PR agent for TOTO. Default: from toto.toml.")
    ] = None,
    mistakes: Annotated[
        OnOff | None, typer.Option(help="The mistakes log for TOTO. Default: from toto.toml.")
    ] = None,
    compare_features: Annotated[
        bool,
        typer.Option(help="Run TOTO with each mix of specialists and review, side by side."),
    ] = False,
    resume: Annotated[
        bool, typer.Option(help="Carry on a benchmark that stopped, keeping its finished runs.")
    ] = False,
) -> None:
    """Compare TOTO with one model doing each task alone, using hidden tests."""
    config = _load_config()
    chosen = {"specialists": specialists, "review": review, "mistakes": mistakes}
    features = config.features.model_copy(
        update={name: value == OnOff.on for name, value in chosen.items() if value is not None}
    )
    variants = bench.feature_variants(features) if compare_features else {bench.TOTO: features}
    names = [name.strip() for name in tasks.split(",") if name.strip()]
    command = " ".join(["uv run toto", *sys.argv[1:]]) if sys.argv[1:2] == ["bench"] else ""
    keep = BENCH_DATA / bench.UNFINISHED
    if not resume:
        typer.echo(f"Each finished run is saved in {keep}; if this stops, carry on with --resume.")
    try:
        record = bench.run_bench(
            config, tasks_dir, names, repeat, typer.echo, devices, variants, command, keep, resume
        )
    except (ValueError, *NETWORK_ERRORS) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(code=1) from error
    raw = bench.save(record, BENCH_DATA)
    keep.unlink(missing_ok=True)
    report = bench.render_results(record)
    if names:
        typer.echo(f"\n{report}\nOnly some tasks ran, so {results} was left alone.")
    else:
        results.parent.mkdir(parents=True, exist_ok=True)
        results.write_text(report, encoding="utf-8")
        typer.echo(f"\nWrote {results}")
    typer.echo(f"Raw numbers: {raw}")


@app.command()
def serve(
    port: Annotated[int | None, typer.Option(help="Port to listen on. Default: 47821.")] = None,
) -> None:
    """Let devices on your Wi-Fi pair with this computer and fetch models from it."""
    config = _with_port(_load_config(), port)
    try:
        asyncio.run(commands.serve(config, typer.echo))
    except KeyboardInterrupt:
        typer.echo("Stopped.")
    except NetworkError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(code=1) from error


@app.command()
def worker(
    coordinator: Annotated[
        str,
        typer.Option(help="Its address, like http://192.168.1.5:47821. Default: find it on Wi-Fi."),
    ] = "",
    name: Annotated[str, typer.Option(help="How the coordinator shows this device.")] = "",
    roles: Annotated[
        str, typer.Option(help="coder, test-runner or both, with a comma. Default: from toto.toml.")
    ] = "",
    model: Annotated[
        str, typer.Option(help="Use this model of the coordinator's, if this device has none.")
    ] = "",
    code: Annotated[
        str, typer.Option(help="The pairing code, if you can't type it in (it works only once).")
    ] = "",
) -> None:
    """Join a coordinator on your Wi-Fi and do jobs for it with this device's model and sandbox."""
    config = _load_config()
    chosen = [role.strip() for role in roles.split(",") if role.strip()] or config.network.roles
    unknown = [role for role in chosen if role not in ROLES]
    if unknown:
        typer.echo(f"Error: unknown role {unknown[0]}. Use: {', '.join(ROLES)}", err=True)
        raise typer.Exit(code=1)
    try:
        asyncio.run(
            commands.work(
                config,
                url=coordinator,
                name=name or device_name(config),
                roles=[role for role in ROLES if role in chosen],
                model=model,
                say=typer.echo,
                ask_code=lambda: code or typer.prompt("Pairing code").strip(),
                choose=_choose_coordinator,
            )
        )
    except KeyboardInterrupt:
        typer.echo("Stopped.")
    except NETWORK_ERRORS as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(code=1) from error


def _choose_coordinator(found: list[Found]) -> Found:
    for number, item in enumerate(found, start=1):
        typer.echo(f"  {number}. {item.name} at {item.url}")
    number = typer.prompt("Which one", type=typer.IntRange(1, len(found)))
    return found[number - 1]


@devices_app.callback(invoke_without_command=True)
def devices_list(context: typer.Context) -> None:
    """Show each paired device: what it does, its model, its job and its last heartbeat."""
    if context.invoked_subcommand:
        return
    views, live = asyncio.run(commands.list_devices())
    if not views:
        typer.echo("No devices are paired. Run `toto serve` here and `toto worker` on them.")
        return
    typer.echo(format_devices(views))
    if not live:
        typer.echo("\nNo coordinator is running here, so this only lists the paired devices.")


@devices_app.command("remove")
def devices_remove(
    device: Annotated[str, typer.Argument(help="The device's name or id.")],
) -> None:
    """Unpair a device. It can't connect again unless it pairs with a new code."""
    removed = commands.remove_device(device)
    if not removed:
        typer.echo(f"No paired device called {device}.", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Removed {', '.join(removed)}.")


def format_devices(views: list[DeviceView]) -> str:
    rows = [("Device", "Status", "Roles", "Model", "Job", "Last heartbeat", "Address")]
    for view in views:
        seen = "" if view.last_seen_s is None else f"{view.last_seen_s:.0f} s ago"
        rows.append(
            (
                view.name,
                view.status,
                ", ".join(view.roles),
                view.model,
                ", ".join(view.jobs),
                seen,
                view.address,
            )
        )
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )


def _with_port(config: TotoConfig, port: int | None) -> TotoConfig:
    if port is None:
        return config
    network = config.network.model_copy(update={"port": port})
    return config.model_copy(update={"network": network})


@models_app.command("list")
def models_list() -> None:
    """Show the models in toto.toml, their size and the disk space they use."""
    config = _load_config()
    if not config.models:
        typer.echo("No models in toto.toml yet. See toto.example.toml for how to add one.")
        return
    with _friendly_errors():
        manager = ModelManager(config)
        typer.echo(format_models(manager.list_models()))
        cached = format_size(manager.cache_size_bytes())
        typer.echo(f"Download cache: {cached} of {config.cache_max_gb:g} GB used")


@models_app.command("pull")
def models_pull(
    names: Annotated[
        list[str] | None, typer.Argument(help="Names from toto.toml. Leave out for all of them.")
    ] = None,
) -> None:
    """Download models."""
    config = _load_config()
    with _friendly_errors():
        manager = ModelManager(config)
        for name in names or list(config.models):
            removed = manager.pull(name, _progress_printer(name))
            if sys.stderr.isatty():
                typer.echo(err=True)  # end the updating progress line
            for file in removed:
                typer.echo(f"Deleted {file} to stay under cache_max_gb")
            typer.echo(f"{name} is ready")


@models_app.command("prune")
def models_prune(
    names: Annotated[
        list[str] | None, typer.Argument(help="Names from toto.toml to delete from this device.")
    ] = None,
) -> None:
    """Delete the named models, or with no names, downloaded files that are no longer needed.

    Without names, only TOTO's own download cache is cleaned. Ollama models are deleted only when
    you name them, and models that aren't in toto.toml are never touched.
    """
    with _friendly_errors():
        manager = ModelManager(_load_config())
        if names:
            freed = manager.delete(names)
            typer.echo(f"Deleted {', '.join(names)} and freed {format_size(freed)}")
        else:
            removed = manager.prune_cache()
            typer.echo(f"Deleted {', '.join(removed)}" if removed else "Nothing to delete")


@sandbox_app.command("build")
def sandbox_build() -> None:
    """Build the Docker image that checks run in. Needs the internet once, about 60 MB."""
    try:
        sandbox.build_image()
    except sandbox.SandboxError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"The sandbox is ready ({sandbox.IMAGE})")


@sandbox_app.callback()
def sandbox_main() -> None:
    """Keep `build` a subcommand: Typer drops the name when a group has only one command."""


def format_models(models: list[ModelInfo]) -> str:
    """Lay the models out as a table with the total disk space. Shared models count once."""
    rows = [("NAME", "BACKEND", "MODEL", "SIZE")]
    for model in models:
        size = "not downloaded" if model.size_bytes is None else format_size(model.size_bytes)
        rows.append((model.name, model.backend, model.source, size))
    widths = [max(len(row[column]) for row in rows) for column in range(3)]
    lines = [
        "  ".join([*(cell.ljust(width) for cell, width in zip(row, widths, strict=False)), row[3]])
        for row in rows
    ]
    unique = {(model.backend, model.source): model.size_bytes or 0 for model in models}
    return "\n".join([*lines, "", f"Total disk used: {format_size(sum(unique.values()))}"])


def format_size(size_bytes: int) -> str:
    """Megabytes for small files like adapters, gigabytes for the rest."""
    if size_bytes < BYTES_PER_GB:
        return f"{size_bytes / 1000**2:.0f} MB"
    return f"{size_bytes / BYTES_PER_GB:.1f} GB"


def _progress_printer(name: str) -> Callable[[str, float | None], None]:
    """Show progress on one updating line, or one line per step when output isn't a terminal."""
    last_status = ""

    def show(status: str, done: float | None) -> None:
        nonlocal last_status
        if sys.stderr.isatty():
            percent = "" if done is None else f" {done:.0%}"
            typer.echo(f"\r{name}: {status}{percent}".ljust(79), nl=False, err=True)
        elif status != last_status:
            typer.echo(f"{name}: {status}", err=True)
        last_status = status

    return show


@contextmanager
def _friendly_errors() -> Iterator[None]:
    """Turn expected problems into one line and exit code 1 instead of a traceback."""
    try:
        yield
    except ModelManagerError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(code=1) from error


def format_report(report: hardware.HardwareReport) -> str:
    """Lay the report out as a two-column table."""
    gpus = [f"{gpu.name} ({gpu.vram_gb} GB)" for gpu in report.gpus] or ["none found"]
    rows = [
        ("OS", report.os),
        ("CPU", f"{report.cpu_name} ({report.cpu_cores} logical cores)"),
        ("RAM", f"{report.ram_gb} GB"),
        *(("GPU", gpu) for gpu in gpus),
        ("Free disk", f"{report.free_disk_gb} GB"),
        ("Suggested role", report.recommended_role),
        ("Suggested model size", report.recommended_model_size),
    ]
    width = max(len(label) for label, _ in rows)
    return "\n".join(f"{label:<{width}}  {value}" for label, value in rows)


def _load_config() -> TotoConfig:
    try:
        return load_config()
    except ConfigError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(code=1) from error
