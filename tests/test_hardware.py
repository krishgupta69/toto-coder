"""The tier rules and the parsing around detection. No test looks at the real hardware."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from toto import hardware
from toto.hardware import Gpu, parse_nvidia_smi, recommend


def gpu(vram_gb: float) -> Gpu:
    return Gpu(name="Test GPU", vram_gb=vram_gb)


@pytest.mark.parametrize(
    ("ram_gb", "vram_gb", "role", "model_size"),
    [
        (15.3, 8188 / 1024, "planner", "7B to 8B"),
        (64, 8, "planner", "7B to 8B"),
        (32, 6, "specialist", "1.5B to 3B"),
        (32, 16, "planner", "7B to 8B"),
        (64, 24564 / 1024, "planner", "24B to 32B"),
    ],
    ids=["RTX 4060 laptop", "lots of RAM", "6 GB card", "16 GB card", "RTX 4090"],
)
def test_gpu_memory_decides_when_there_is_a_useful_gpu(
    ram_gb: float, vram_gb: float, role: str, model_size: str
) -> None:
    assert recommend(ram_gb, [gpu(vram_gb)]) == (role, model_size)


@pytest.mark.parametrize(
    ("ram_gb", "role", "model_size"),
    [
        (0, "test-runner", "none"),
        (4, "test-runner", "none"),
        (7.7, "specialist", "1.5B to 3B"),
        (15.3, "specialist", "7B to 8B"),
        (64, "planner", "24B to 32B"),
    ],
    ids=["unknown RAM", "4 GB", "8 GB laptop", "16 GB laptop", "64 GB desktop"],
)
def test_half_the_ram_decides_without_a_gpu(ram_gb: float, role: str, model_size: str) -> None:
    assert recommend(ram_gb, []) == (role, model_size)


def test_a_gpu_too_small_for_a_model_is_ignored() -> None:
    assert recommend(16, [gpu(2)]) == recommend(16, [])


def test_only_the_biggest_gpu_counts() -> None:
    assert recommend(32, [gpu(4), gpu(8), gpu(8)]) == ("planner", "7B to 8B")


def test_parse_nvidia_smi() -> None:
    output = "NVIDIA GeForce RTX 4060 Laptop GPU, 8188 MiB\nNVIDIA T4, rev 2, 16384 MiB\n"

    assert parse_nvidia_smi(output) == [
        Gpu(name="NVIDIA GeForce RTX 4060 Laptop GPU", vram_gb=8.0),
        Gpu(name="NVIDIA T4, rev 2", vram_gb=16.0),
    ]


@pytest.mark.parametrize("output", ["", "No devices were found", "NVIDIA GH200, [N/A]", ", 8 MiB"])
def test_parse_nvidia_smi_skips_lines_it_cannot_use(output: str) -> None:
    assert parse_nvidia_smi(output) == []


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("nvidia-smi"),
        subprocess.CalledProcessError(9, "nvidia-smi"),
        subprocess.TimeoutExpired("nvidia-smi", 10),
    ],
    ids=["missing", "fails", "hangs"],
)
def test_a_broken_tool_means_no_gpu(error: Exception, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_run(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr(subprocess, "run", broken_run)

    assert hardware._nvidia_gpus() == []


def test_apple_silicon_shares_two_thirds_of_its_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = SimpleNamespace(system=lambda: "Darwin", machine=lambda: "arm64")
    monkeypatch.setattr(hardware, "platform", fake)

    gpus = hardware._apple_gpus("Apple M2", 24)

    assert gpus == [Gpu(name="Apple M2 (shared memory)", vram_gb=16)]


def test_free_disk_works_before_the_folder_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_usage(path: Path) -> SimpleNamespace:
        if path != tmp_path:
            raise FileNotFoundError(path)
        return SimpleNamespace(free=50 * 1024**3)

    monkeypatch.setattr(hardware.shutil, "disk_usage", fake_usage)

    assert hardware._free_disk_gb(tmp_path / "not" / "yet") == 50


def test_scan_still_reports_when_nothing_can_be_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hardware, "_total_ram_gb", lambda: 0.0)
    monkeypatch.setattr(hardware, "_cpu_name", lambda: "unknown")
    monkeypatch.setattr(hardware, "_run", lambda command: None)
    monkeypatch.setattr(hardware, "_apple_gpus", lambda cpu_name, ram_gb: [])
    monkeypatch.setattr(hardware, "_free_disk_gb", lambda path: 0.0)
    monkeypatch.setattr(hardware.os, "cpu_count", lambda: None)

    report = hardware.scan()

    assert (report.cpu_cores, report.gpus) == (1, [])
    assert (report.recommended_role, report.recommended_model_size) == ("test-runner", "none")


def test_a_phone_is_called_android_and_gets_its_cpu_name(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = SimpleNamespace(
        system=lambda: "Android", android_ver=lambda: SimpleNamespace(release="16")
    )
    monkeypatch.setattr(hardware, "platform", fake)
    monkeypatch.setattr(hardware, "_linux_cpu_name", lambda: "Phone CPU")

    assert hardware._os_name() == "Android 16"
    assert hardware._cpu_name() == "Phone CPU"
