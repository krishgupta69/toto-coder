"""The commands, run in-process with a fake hardware report."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from toto import hardware
from toto.cli import PLANNED_COMMANDS, app
from toto.hardware import Gpu, HardwareReport

runner = CliRunner()

REPORT = HardwareReport(
    os="Windows 11",
    cpu_name="Test CPU",
    cpu_cores=16,
    ram_gb=15.3,
    gpus=[Gpu(name="Test GPU", vram_gb=8.0)],
    free_disk_gb=100.0,
    recommended_role="planner",
    recommended_model_size="7B to 8B",
)


@pytest.fixture(autouse=True)
def fake_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hardware, "scan", lambda disk_path: REPORT)


def test_scan_prints_a_table() -> None:
    result = runner.invoke(app, ["scan"])

    assert result.exit_code == 0
    for text in ("Test CPU (16 logical cores)", "Test GPU (8.0 GB)", "planner", "7B to 8B"):
        assert text in result.output


def test_scan_says_when_there_is_no_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    no_gpu = REPORT.model_copy(update={"gpus": []})
    monkeypatch.setattr(hardware, "scan", lambda disk_path: no_gpu)

    assert "none found" in runner.invoke(app, ["scan"]).output


def test_scan_json_is_the_raw_report() -> None:
    result = runner.invoke(app, ["scan", "--json"])

    assert HardwareReport.model_validate_json(result.output) == REPORT


def test_bad_config_is_a_short_error_not_a_traceback() -> None:
    Path("toto.toml").write_text("nope = 1", encoding="utf-8")

    result = runner.invoke(app, ["scan"])

    assert result.exit_code == 1
    assert "Error: Invalid settings" in result.stderr
    assert "nope" in result.stderr


@pytest.mark.parametrize("name", PLANNED_COMMANDS)
def test_planned_commands_say_when_they_arrive(name: str) -> None:
    result = runner.invoke(app, [name, "some argument", "--repo", "."])

    assert result.exit_code == 0
    assert PLANNED_COMMANDS[name][0] in result.output
