"""Look at this device and suggest its job in the swarm.

Detection uses only the standard library and tools the OS already has. Anything that can't be
detected is reported as unknown or zero; a scan never fails because a tool is missing.
"""

import logging
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

logger = logging.getLogger(__name__)

Role = Literal["planner", "specialist", "test-runner"]

NVIDIA_SMI = ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"]
MIB_PER_GB = 1024
BYTES_PER_GB = 1024**3

# macOS lets the GPU use about two thirds of the memory it shares with the CPU.
APPLE_GPU_SHARE = 2 / 3
# Without a GPU the model shares RAM with the OS, the editor and the sandbox, so count half.
CPU_RAM_SHARE = 1 / 2

# The model tiers table in docs/ARCHITECTURE.md, biggest first: (from GB, role, model size).
# The table has no row for 16 to 24 GB, so that range stays in the 8 GB tier.
TIERS: tuple[tuple[int, Role, str], ...] = (
    (24, "planner", "24B to 32B"),
    (8, "specialist", "7B to 8B"),
    (4, "specialist", "1.5B to 3B"),
    (0, "test-runner", "none"),
)
SMALLEST_MODEL_GB = 4
SMALL_PLANNER_GB = 8


class Gpu(BaseModel):
    """A GPU and the memory models can use on it."""

    name: str
    vram_gb: float


class HardwareReport(BaseModel):
    """What `toto scan` found. `cpu_cores` counts logical cores."""

    os: str
    cpu_name: str
    cpu_cores: int
    ram_gb: float
    gpus: list[Gpu]
    free_disk_gb: float
    recommended_role: Role
    recommended_model_size: str


def scan(disk_path: Path | None = None) -> HardwareReport:
    """Describe this device. `disk_path` is where models are stored (default: home folder)."""
    ram_gb = _total_ram_gb()
    cpu_name = _cpu_name()
    gpus = _nvidia_gpus() or _apple_gpus(cpu_name, ram_gb)
    role, model_size = recommend(ram_gb, gpus)
    return HardwareReport(
        os=_os_name(),
        cpu_name=cpu_name,
        cpu_cores=os.cpu_count() or 1,
        ram_gb=round(ram_gb, 1),
        gpus=gpus,
        free_disk_gb=_free_disk_gb(disk_path or Path.home()),
        recommended_role=role,
        recommended_model_size=model_size,
    )


def recommend(ram_gb: float, gpus: list[Gpu]) -> tuple[Role, str]:
    """Pick a role and model size from the tiers table.

    Memory is rounded to whole GB because devices report slightly less than their label: an
    "8 GB" RTX 4060 has 7.996 GB. Only the biggest GPU counts, since one model runs on one GPU.
    """
    vram_gb = round(max((gpu.vram_gb for gpu in gpus), default=0))
    has_useful_gpu = vram_gb >= SMALLEST_MODEL_GB
    memory_gb = vram_gb if has_useful_gpu else round(ram_gb * CPU_RAM_SHARE)

    role, model_size = next((role, size) for start, role, size in TIERS if memory_gb >= start)
    if has_useful_gpu and memory_gb >= SMALL_PLANNER_GB:
        role = "planner"  # fast enough to plan; the same model on a CPU is better as a specialist
    return role, model_size


def parse_nvidia_smi(output: str) -> list[Gpu]:
    """Read `name, 8188 MiB` lines. Lines without a memory size, like `[N/A]`, are skipped."""
    gpus = []
    for line in output.splitlines():
        name, _, memory = line.rpartition(",")
        match = re.fullmatch(r"(\d+)\s*MiB", memory.strip())
        if name.strip() and match:
            vram_gb = round(int(match.group(1)) / MIB_PER_GB, 1)
            gpus.append(Gpu(name=name.strip(), vram_gb=vram_gb))
    return gpus


def _nvidia_gpus() -> list[Gpu]:
    return parse_nvidia_smi(_run(NVIDIA_SMI) or "")


def _apple_gpus(cpu_name: str, ram_gb: float) -> list[Gpu]:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return []
    return [Gpu(name=f"{cpu_name} (shared memory)", vram_gb=round(ram_gb * APPLE_GPU_SHARE, 1))]


def _os_name() -> str:
    if platform.system() == "Darwin":
        return f"macOS {platform.mac_ver()[0]}"
    if platform.system() == "Android":  # what Python 3.13 and later say in Termux
        return f"Android {platform.android_ver().release}".strip()
    return f"{platform.system()} {platform.release()}"


def _cpu_name() -> str:
    readers = {
        "Windows": _windows_cpu_name,
        "Darwin": lambda: _run(["sysctl", "-n", "machdep.cpu.brand_string"]),
        "Linux": _linux_cpu_name,
        "Android": _linux_cpu_name,
    }
    name = None
    try:
        name = readers.get(platform.system(), lambda: None)()
    except (OSError, ImportError) as error:
        logger.debug("Could not read the CPU name: %s", error)
    return (name or platform.processor() or platform.machine() or "unknown").strip()


def _windows_cpu_name() -> str:
    import winreg

    path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
        return str(winreg.QueryValueEx(key, "ProcessorNameString")[0])


def _linux_cpu_name() -> str | None:
    cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
    match = re.search(r"^model name\s*:\s*(.+)$", cpuinfo, re.MULTILINE)
    return match.group(1) if match else None


def _total_ram_gb() -> float:
    try:
        if platform.system() == "Windows":
            total = _windows_ram_bytes()
        elif platform.system() == "Darwin":
            total = int(_run(["sysctl", "-n", "hw.memsize"]) or 0)
        else:
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError) as error:
        logger.debug("RAM detection failed: %s", error)
        total = 0
    if total <= 0:
        logger.warning("Could not read how much RAM this device has; reporting 0 GB.")
        return 0.0
    return total / BYTES_PER_GB


def _windows_ram_bytes() -> int:
    import ctypes

    class MemoryStatus(ctypes.Structure):
        """MEMORYSTATUSEX from the Windows API."""

        _fields_ = [
            ("length", ctypes.c_ulong),
            ("memory_load", ctypes.c_ulong),
            ("total_physical", ctypes.c_ulonglong),
            ("available_physical", ctypes.c_ulonglong),
            ("total_page_file", ctypes.c_ulonglong),
            ("available_page_file", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong),
            ("available_virtual", ctypes.c_ulonglong),
            ("available_extended_virtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx failed")
    return status.total_physical


def _free_disk_gb(path: Path) -> float:
    """Free space on the disk that holds `path`, even if the folder doesn't exist yet."""
    for folder in (path, *path.parents):
        try:
            return round(shutil.disk_usage(folder).free / BYTES_PER_GB, 1)
        except OSError:
            continue
    logger.warning("Could not read the free disk space for %s; reporting 0 GB.", path)
    return 0.0


def _run(command: list[str]) -> str | None:
    """Return a command's output, or None if it's missing, fails or hangs."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.debug("%s is not available: %s", command[0], error)
        return None
    return result.stdout.strip()
