"""Who is doing which job, and taking jobs back from devices that disappear.

A job waits on the board until a device that fits it asks for work. The device then holds a lease
on it. A lease lasts `lease_timeout_s` and every heartbeat that names it renews it. A device that
misses 3 heartbeats in a row is lost, and its jobs go back on the board for another device at once.
An answer for a lease that was taken back is ignored, so a job never ends twice.

Everything here runs on one asyncio loop and nothing waits while changing state, so there are no
locks (the same rule as the scheduler).
"""

import asyncio
import contextlib
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from toto.net.protocol import DeviceView, Registration

logger = logging.getLogger(__name__)

LEASE_TIMEOUT_S = 180.0
HEARTBEAT_S = 10.0
MISSED_HEARTBEATS = 3
MAX_DEVICE_ERRORS = 3  # a job that 3 devices couldn't do fails
REST_S = 30.0  # a device whose model or sandbox failed gets no jobs for this long
NO_DEVICE_S = 60.0  # a job that no device can take fails after this long
CHECK_SLOTS = 2  # checks a test runner does at once, apart from the jobs it writes
ANSWER_TOKENS = 1024  # room a model needs for its answer, on top of the prompt
CHARS_PER_TOKEN = 4

JobKind = Literal["code", "check"]
Status = Literal["idle", "working", "resting", "lost", "not registered"]


class NoDeviceError(Exception):
    """No device that is still here can do this job."""


class DeviceFailed(Exception):
    """Devices took the job but couldn't do it, too many times."""


@dataclass(frozen=True)
class Needs:
    """What a device must have to take a job."""

    kind: JobKind
    specialist: str = ""
    prompt_chars: int = 0

    def describe(self) -> str:
        if self.kind == "check":
            return "a device with the test-runner role"
        tokens = self.prompt_chars // CHARS_PER_TOKEN + ANSWER_TOKENS
        return f"a coder for {self.specialist} with room for about {tokens} tokens"


@dataclass(eq=False)
class Ticket:
    """A job waiting for a device or being done by one."""

    id: str
    label: str
    needs: Needs
    job: Any
    future: asyncio.Future[tuple[Any, str]]
    lease: str | None = None
    errors: list[str] = field(default_factory=list)
    unwanted_since: float | None = None  # when it was first seen that no device fits


@dataclass(eq=False)
class Lease:
    id: str
    ticket: Ticket
    device: str
    granted: float
    renewed: float


@dataclass(eq=False)
class Device:
    id: str
    name: str
    address: str
    registration: Registration | None
    last_seen: float
    local: bool = False
    lost: bool = False
    resting_until: float = 0.0


class LeaseBook:
    def __init__(
        self,
        lease_timeout_s: float = LEASE_TIMEOUT_S,
        heartbeat_s: float = HEARTBEAT_S,
        no_device_s: float = NO_DEVICE_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.lease_timeout_s = lease_timeout_s
        self.heartbeat_s = heartbeat_s
        self._no_device_s = no_device_s
        self._clock = clock
        self._tickets: list[Ticket] = []
        self._leases: dict[str, Lease] = {}
        self._devices: dict[str, Device] = {}
        self._changed = asyncio.Event()

    # Devices

    def join(
        self, device_id: str, name: str, address: str, registration: Registration, local: bool
    ) -> None:
        """A device registered (again). Leases it held before are no longer its own."""
        self._give_back([lease for lease in self._leases.values() if lease.device == device_id])
        self._devices[device_id] = Device(
            device_id, name, address, registration, self._clock(), local=local
        )
        self._wake()

    def seen(self, device_id: str, name: str = "", address: str = "") -> None:
        """Any signed request shows that a device is still there."""
        device = self._devices.get(device_id)
        if device is None:
            self._devices[device_id] = Device(device_id, name, address, None, self._clock())
            return
        if device.lost:
            logger.info("%s is back", device.name)
        device.last_seen = self._clock()
        device.lost = False
        device.address = address or device.address

    def is_registered(self, device_id: str) -> bool:
        device = self._devices.get(device_id)
        return device is not None and device.registration is not None

    def forget(self, device_id: str) -> None:
        """A device was unpaired: take its jobs back now."""
        self._give_back([lease for lease in self._leases.values() if lease.device == device_id])
        self._devices.pop(device_id, None)

    def heartbeat(self, device_id: str, lease_ids: list[str]) -> list[str]:
        """Renew the leases the device names. Returns the ones it should stop working on."""
        self.seen(device_id)
        now = self._clock()
        listed = set(lease_ids)
        forgotten = []
        for lease in self._leases.values():
            if lease.device != device_id:
                continue
            if lease.id in listed:
                lease.renewed = now
            elif now - lease.granted > self.heartbeat_s:
                forgotten.append(lease)  # it should have been named by now: the worker lost it
        self._give_back(forgotten)
        return [id_ for id_ in lease_ids if not self._holds(device_id, id_)]

    # Jobs

    def submit(self, label: str, needs: Needs, job: Any) -> Ticket:
        """Put a job on the board. Its future gets (answer, device name) or an error."""
        future = asyncio.get_running_loop().create_future()
        ticket = Ticket(f"T-{secrets.token_hex(8)}", label, needs, job, future)
        self._tickets.append(ticket)
        self._wake()
        return ticket

    def withdraw(self, ticket: Ticket) -> None:
        """The run stopped waiting for this job."""
        if ticket in self._tickets:
            self._tickets.remove(ticket)
        if ticket.lease:
            self._leases.pop(ticket.lease, None)

    async def take(self, device_id: str, wait_s: float) -> Lease | None:
        """The oldest job this device fits, waiting up to `wait_s` for one to come."""
        deadline = self._clock() + wait_s
        while True:
            self.sweep()
            device = self._devices.get(device_id)
            ticket = self._next_for(device) if device else None
            if device and ticket:
                return self._grant(ticket, device)
            remaining = deadline - self._clock()
            if remaining <= 0:
                return None
            changed = self._changed
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(changed.wait(), timeout=min(remaining, self.heartbeat_s))

    def finish(
        self, device_id: str, lease_id: str, answer: Any = None, error: str | None = None
    ) -> bool:
        """A device answered. Returns False if the lease isn't its own any more."""
        lease = self._leases.get(lease_id)
        if lease is None or lease.device != device_id:
            logger.info("Ignored an answer for lease %s, which was taken back", lease_id)
            return False
        del self._leases[lease_id]
        ticket = lease.ticket
        ticket.lease = None
        device = self._devices.get(device_id)
        name = device.name if device else device_id
        if error is None:
            self._close(ticket, result=(answer, name))
            return True
        ticket.errors.append(f"{name}: {error}")
        logger.warning("%s couldn't do %s: %s", name, ticket.label, error)
        if device and not device.local:
            device.resting_until = self._clock() + REST_S
        if len(ticket.errors) >= MAX_DEVICE_ERRORS:
            self._close(ticket, error=DeviceFailed("; ".join(ticket.errors)))
        else:
            self._wake()
        return True

    def _holds(self, device_id: str, lease_id: str) -> bool:
        lease = self._leases.get(lease_id)
        return lease is not None and lease.device == device_id

    def give_back(self, lease_id: str) -> None:
        """The device never got this lease (it hung up while waiting), so offer it again."""
        lease = self._leases.get(lease_id)
        if lease:
            self._give_back([lease])

    # Keeping things moving

    def sweep(self) -> None:
        """Take jobs back from lost devices and expired leases; fail jobs nobody can take."""
        now = self._clock()
        lost_after = self.heartbeat_s * MISSED_HEARTBEATS
        for device in self._devices.values():
            if not device.local and not device.lost and now - device.last_seen > lost_after:
                device.lost = True
                logger.warning("Lost %s: no heartbeat for %.0f s", device.name, lost_after)
        stale = [
            lease
            for lease in self._leases.values()
            if _gone(self._devices.get(lease.device)) or now - lease.renewed > self.lease_timeout_s
        ]
        self._give_back(stale)
        for ticket in [ticket for ticket in self._tickets if ticket.lease is None]:
            if any(_fits(device, ticket.needs) for device in self._present()):
                ticket.unwanted_since = None
            elif ticket.unwanted_since is None:
                ticket.unwanted_since = now
            elif now - ticket.unwanted_since > self._no_device_s:
                problem = f"No device that is here can do {ticket.label}: it needs "
                self._close(ticket, error=NoDeviceError(problem + ticket.needs.describe() + "."))

    def devices(self) -> list[DeviceView]:
        now = self._clock()
        views = []
        for device in self._devices.values():
            leases = [lease for lease in self._leases.values() if lease.device == device.id]
            info = device.registration
            views.append(
                DeviceView(
                    id=device.id,
                    name=device.name,
                    address=device.address,
                    roles=info.roles if info else [],
                    model=info.model.name if info and info.model else "",
                    status=_status(device, leases, now),
                    jobs=[lease.ticket.label for lease in leases],
                    last_seen_s=None if device.local else round(now - device.last_seen, 1),
                )
            )
        return views

    def waiting(self) -> int:
        return sum(ticket.lease is None for ticket in self._tickets)

    # Inside

    def _present(self) -> list[Device]:
        return [d for d in self._devices.values() if not d.lost and d.registration is not None]

    def _next_for(self, device: Device) -> Ticket | None:
        if device.lost or device.registration is None or device.resting_until > self._clock():
            return None
        mine = [lease for lease in self._leases.values() if lease.device == device.id]
        writing = sum(lease.ticket.needs.kind == "code" for lease in mine)
        free = {
            "code": writing < device.registration.slots,
            "check": len(mine) - writing < CHECK_SLOTS,
        }
        return next(
            (
                ticket
                for ticket in self._tickets
                if ticket.lease is None and free[ticket.needs.kind] and _fits(device, ticket.needs)
            ),
            None,
        )

    def _grant(self, ticket: Ticket, device: Device) -> Lease:
        now = self._clock()
        lease = Lease(f"L-{secrets.token_hex(8)}", ticket, device.id, now, now)
        ticket.lease = lease.id
        self._leases[lease.id] = lease
        return lease

    def _give_back(self, leases: list[Lease]) -> None:
        for lease in leases:
            if self._leases.pop(lease.id, None) is None:
                continue
            lease.ticket.lease = None
            device = self._devices.get(lease.device)
            logger.info(
                "%s goes back on the board (it was with %s)",
                lease.ticket.label,
                device.name if device else lease.device,
            )
        if leases:
            self._wake()

    def _close(
        self,
        ticket: Ticket,
        result: tuple[Any, str] | None = None,
        error: Exception | None = None,
    ) -> None:
        if ticket in self._tickets:
            self._tickets.remove(ticket)
        if ticket.future.done():
            return  # the run stopped waiting
        if error is not None:
            ticket.future.set_exception(error)
        else:
            ticket.future.set_result(result)  # type: ignore[arg-type]

    def _wake(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()


def _gone(device: Device | None) -> bool:
    return device is None or device.lost


def _fits(device: Device, needs: Needs) -> bool:
    info = device.registration
    if info is None:
        return False
    if needs.kind == "check":
        return "test-runner" in info.roles and info.sandbox is not None
    if "coder" not in info.roles or info.model is None:
        return False
    if info.specialists and needs.specialist not in info.specialists:
        return False
    tokens = needs.prompt_chars // CHARS_PER_TOKEN + ANSWER_TOKENS
    return not info.model.context or info.model.context >= tokens


def _status(device: Device, leases: list[Lease], now: float) -> Status:
    if device.lost:
        return "lost"
    if device.registration is None:
        return "not registered"
    if leases:
        return "working"
    return "resting" if device.resting_until > now else "idle"


def job_loops(registration: Registration) -> int:
    """How many jobs a device should ask for at once to use all of its slots."""
    writing = registration.slots if "coder" in registration.roles else 0
    return writing + (CHECK_SLOTS if "test-runner" in registration.roles else 0)
