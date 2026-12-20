"""Where jobs are done: on this computer, or on any device that joined it (see `toto.net`).

A run only ever asks two things: write the change for a job, and run a job's check. `LocalDevices`
does both here. `toto.net.coordinator.NetworkDevices` puts them on a board that every paired device,
this one included, takes work from.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from toto.graph import Check
from toto.models.client import ModelClient
from toto.sandbox import CheckResult, SandboxMode, run_check
from toto.worker import JobInput, JobResult, run_job

THIS_COMPUTER = "this computer"


class DeviceError(Exception):
    """No device could do a job: none fits it, or the ones that took it failed."""


class Devices(Protocol):
    async def write(self, job: JobInput, context: str) -> tuple[JobResult, str]:
        """The job's change and the name of the device that wrote it."""
        ...

    async def check(self, check: Check, project: Path, files: Sequence[str]) -> CheckResult:
        """Run `check` on the project in `project`. `files` are the job's own files."""
        ...


class LocalDevices:
    """Everything on this computer: its own model and its own sandbox."""

    def __init__(self, client: ModelClient, sandbox: SandboxMode) -> None:
        self.client = client
        self.sandbox = sandbox

    async def write(self, job: JobInput, context: str) -> tuple[JobResult, str]:
        return await run_job(job, context, self.client), THIS_COMPUTER

    async def check(self, check: Check, project: Path, files: Sequence[str]) -> CheckResult:
        return await run_check(check, project, files, self.sandbox)
