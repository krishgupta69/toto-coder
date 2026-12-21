"""The commands, run in-process with a fake hardware report."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from toto import hardware
from toto.cli import app, format_size
from toto.hardware import Gpu, HardwareReport
from toto.models.manager import ModelInfo, ModelManager, ModelManagerError
from toto.net.pairing import DeviceStore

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


def test_devices_says_how_to_add_one_when_there_are_none() -> None:
    result = runner.invoke(app, ["devices"])

    assert result.exit_code == 0
    assert "No devices are paired" in result.output


def test_devices_lists_paired_devices_and_removes_them(isolated_config: Path) -> None:
    store = DeviceStore(isolated_config / "coordinator" / "devices.json", "omen")
    store.add("old-laptop")

    listed = runner.invoke(app, ["devices"])
    removed = runner.invoke(app, ["devices", "remove", "old-laptop"])
    again = runner.invoke(app, ["devices", "remove", "old-laptop"])

    assert "old-laptop" in listed.output and "offline" in listed.output
    assert "No coordinator is running here" in listed.output
    assert removed.exit_code == 0 and "Removed old-laptop" in removed.output
    assert again.exit_code == 1


def test_worker_refuses_an_unknown_role() -> None:
    result = runner.invoke(app, ["worker", "--roles", "boss"])

    assert result.exit_code == 1
    assert "unknown role boss" in result.stderr


MODELS_TOML = """
[models.planner]
backend = "ollama"
model = "tiny:7b"
[models.worker]
backend = "ollama"
model = "tiny:7b"
"""


def test_models_list_counts_a_shared_model_once(monkeypatch: pytest.MonkeyPatch) -> None:
    Path("toto.toml").write_text(MODELS_TOML, encoding="utf-8")
    models = [
        ModelInfo(name=name, backend="ollama", source="tiny:7b", size_bytes=4_500_000_000)
        for name in ("planner", "worker")
    ]
    monkeypatch.setattr(ModelManager, "list_models", lambda self: models)
    monkeypatch.setattr(ModelManager, "cache_size_bytes", lambda self: 0)

    result = runner.invoke(app, ["models", "list"])

    assert result.exit_code == 0
    assert result.output.count("4.5 GB") == 3  # one per row, and once in the total
    assert "Total disk used: 4.5 GB" in result.output


def test_small_files_are_shown_in_megabytes() -> None:
    assert format_size(38_000_000) == "38 MB"
    assert format_size(6_550_000_000) == "6.5 GB"


def test_models_list_without_models_points_to_the_example() -> None:
    assert "toto.example.toml" in runner.invoke(app, ["models", "list"]).output


def test_models_pull_without_names_pulls_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    Path("toto.toml").write_text(MODELS_TOML, encoding="utf-8")
    pulled: list[str] = []

    def fake_pull(self: ModelManager, name: str, on_progress: object) -> list[str]:
        pulled.append(name)
        return []

    monkeypatch.setattr(ModelManager, "pull", fake_pull)

    result = runner.invoke(app, ["models", "pull"])

    assert pulled == ["planner", "worker"]
    assert "worker is ready" in result.output


def test_models_prune_deletes_ollama_models_only_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    deleted: list[list[str]] = []
    monkeypatch.setattr(ModelManager, "delete", lambda self, names: deleted.append(names) or 0)
    monkeypatch.setattr(ModelManager, "prune_cache", lambda self: [])

    assert "Nothing to delete" in runner.invoke(app, ["models", "prune"]).output
    assert deleted == []
    runner.invoke(app, ["models", "prune", "worker"])
    assert deleted == [["worker"]]


def test_model_problems_are_a_short_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: ModelManager) -> list[str]:
        raise ModelManagerError("the disk is on fire")

    monkeypatch.setattr(ModelManager, "prune_cache", broken)

    result = runner.invoke(app, ["models", "prune"])

    assert result.exit_code == 1
    assert "Error: the disk is on fire" in result.stderr


def test_bench_resume_is_passed_on_and_its_problems_are_a_short_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from toto import bench  # noqa: PLC0415

    seen: dict[str, object] = {}

    def fake_run_bench(*args: object) -> None:
        seen["keep"], seen["resume"] = args[-2:]
        raise bench.BenchError("There's no unfinished benchmark to carry on.")

    monkeypatch.setattr(bench, "run_bench", fake_run_bench)

    result = runner.invoke(app, ["bench", "--resume"])

    assert result.exit_code == 1
    assert "no unfinished benchmark" in result.output
    assert seen == {"keep": Path(".toto/bench/unfinished.json"), "resume": True}
