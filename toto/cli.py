"""The `toto` command."""

import logging
from collections.abc import Callable
from typing import Annotated

import typer

from toto import hardware
from toto.config import ConfigError, TotoConfig, load_config

app = typer.Typer(
    help="TOTO Coder: small local AI models that write code together on the devices you own.",
    no_args_is_help=True,
    add_completion=False,
)

# Commands that don't work yet: name -> (when it arrives, what it will do).
PLANNED_COMMANDS = {
    "models": ("later on Day 1", "List, download and delete local models."),
    "run": ("on Day 3", "Build a coding request with the swarm."),
    "bench": ("on Day 4", "Compare the swarm with one model working alone."),
    "serve": ("on Day 5", "Let other devices on your Wi-Fi join this one."),
    "worker": ("on Day 5", "Join a coordinator and take jobs from it."),
    "devices": ("on Day 5", "Show the devices in the swarm."),
}


@app.callback()
def main() -> None:
    """Set up logging for every command."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")


@app.command()
def scan(
    json_output: Annotated[
        bool, typer.Option("--json", help="Print the raw report as JSON.")
    ] = False,
) -> None:
    """Show this device's hardware and the role and model size that suit it."""
    report = hardware.scan(_load_config().cache_dir)
    typer.echo(report.model_dump_json(indent=2) if json_output else format_report(report))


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


def _planned(name: str, arrives: str) -> Callable[[], None]:
    def command() -> None:
        typer.echo(f"`toto {name}` isn't built yet. It arrives {arrives}.")

    return command


for _name, (_arrives, _help) in PLANNED_COMMANDS.items():
    # Accept any arguments, so `toto run "add a page" --repo .` gets the message, not a usage error.
    app.command(
        _name,
        help=f"{_help} (arrives {_arrives})",
        context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
    )(_planned(_name, _arrives))
