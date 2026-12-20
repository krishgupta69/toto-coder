"""The job board: who gets which job, and taking jobs back from devices that disappear."""

import asyncio

import pytest

from toto.net.leases import (
    MAX_DEVICE_ERRORS,
    DeviceFailed,
    LeaseBook,
    Needs,
    NoDeviceError,
    job_loops,
)
from toto.net.protocol import ModelSummary, Registration


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def device(
    roles: tuple[str, ...] = ("coder",),
    specialists: tuple[str, ...] = (),
    context: int = 8192,
    slots: int = 1,
) -> Registration:
    return Registration(
        name="x",
        os="test",
        cpu_cores=1,
        ram_gb=8,
        gpus=[],
        roles=list(roles),  # type: ignore[arg-type]
        specialists=list(specialists),
        model=ModelSummary(name="m", context=context) if "coder" in roles else None,
        sandbox="docker" if "test-runner" in roles else None,
        slots=slots,
        toto_version="test",
    )


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def book(clock: Clock) -> LeaseBook:
    return LeaseBook(lease_timeout_s=180, heartbeat_s=10, no_device_s=60, clock=clock)


CODE = Needs("code", "python", 100)


async def test_a_lost_device_s_job_goes_to_another_and_its_late_answer_is_ignored(
    book: LeaseBook, clock: Clock
) -> None:
    book.join("a", "laptop", "", device(), local=False)
    book.join("b", "phone", "", device(), local=False)
    ticket = book.submit("t1", CODE, "job")
    lease = await book.take("a", 0)
    assert lease is not None
    assert await book.take("b", 0) is None  # nothing else to do

    clock.now += 29
    book.seen("b")
    book.sweep()
    assert await book.take("b", 0) is None  # 29 s without a heartbeat is not lost yet
    clock.now += 2
    book.seen("b")
    again = await book.take("b", 0)  # 31 s: three heartbeats missed

    assert again is not None and again.ticket is ticket
    assert not book.finish("a", lease.id, "late answer")
    assert book.finish("b", again.id, "answer")
    assert await ticket.future == ("answer", "phone")
    assert [d.status for d in book.devices()] == ["lost", "idle"]


async def test_a_device_that_comes_back_can_work_again(book: LeaseBook, clock: Clock) -> None:
    book.join("a", "laptop", "", device(), local=False)
    clock.now += 60
    book.sweep()
    assert book.devices()[0].status == "lost"

    book.seen("a")
    book.submit("t1", CODE, "job")

    assert await book.take("a", 0) is not None


async def test_a_lease_that_isn_t_renewed_expires(book: LeaseBook, clock: Clock) -> None:
    book.join("a", "laptop", "", device(), local=False)
    book.submit("t1", CODE, "job")
    lease = await book.take("a", 0)
    assert lease is not None

    for _ in range(18):  # heartbeats that name the lease keep it
        clock.now += 10
        assert book.heartbeat("a", [lease.id]) == []
    book.sweep()
    assert book.waiting() == 0

    for _ in range(19):  # heartbeats from a device that forgot it don't
        clock.now += 10
        book.seen("a")
        book.sweep()
    assert book.waiting() == 1


async def test_a_heartbeat_that_leaves_out_a_lease_gives_it_back(
    book: LeaseBook, clock: Clock
) -> None:
    book.join("a", "laptop", "", device(), local=False)
    book.submit("t1", CODE, "job")
    lease = await book.take("a", 0)
    assert lease is not None

    assert book.heartbeat("a", []) == []  # just granted: the answer may still be on its way
    clock.now += 11
    assert book.heartbeat("a", ["L-0000000000000000"]) == ["L-0000000000000000"]

    assert book.waiting() == 1


async def test_jobs_only_go_to_devices_that_fit(book: LeaseBook) -> None:
    book.join("css", "css only", "", device(specialists=("css",)), local=False)
    book.join("small", "small model", "", device(context=2048), local=False)
    book.join("runner", "tests only", "", device(roles=("test-runner",)), local=False)
    book.submit("big python job", Needs("code", "python", 8000 * 4), "job")
    book.submit("a check", Needs("check"), "check")

    assert await book.take("css", 0) is None
    assert await book.take("small", 0) is None
    lease = await book.take("runner", 0)

    assert lease is not None and lease.ticket.label == "a check"


async def test_a_device_does_as_many_jobs_at_once_as_it_has_slots(book: LeaseBook) -> None:
    both = device(roles=("coder", "test-runner"), slots=1)
    book.join("a", "laptop", "", both, local=False)
    for name in ("t1", "t2"):
        book.submit(name, CODE, "job")
    book.submit("check", Needs("check"), "check")

    first, second = await book.take("a", 0), await book.take("a", 0)

    assert first and first.ticket.label == "t1"
    assert second and second.ticket.label == "check"  # writing is full, checks aren't
    assert job_loops(both) == 3


async def test_a_job_no_device_can_do_fails_after_a_while(book: LeaseBook, clock: Clock) -> None:
    book.join("a", "laptop", "", device(roles=("test-runner",)), local=False)
    ticket = book.submit("t1", CODE, "job")

    book.sweep()
    clock.now += 61
    book.seen("a")
    book.sweep()

    with pytest.raises(NoDeviceError, match="t1"):
        await ticket.future


async def test_a_job_that_keeps_failing_on_devices_fails(book: LeaseBook, clock: Clock) -> None:
    book.join("a", "laptop", "", device(), local=True)
    ticket = book.submit("t1", CODE, "job")

    for _ in range(MAX_DEVICE_ERRORS):
        lease = await book.take("a", 0)
        assert lease is not None
        book.finish("a", lease.id, error="the model server isn't running")

    with pytest.raises(DeviceFailed, match="model server"):
        await ticket.future


async def test_a_device_whose_model_failed_rests(book: LeaseBook, clock: Clock) -> None:
    book.join("a", "laptop", "", device(), local=False)
    book.submit("t1", CODE, "job")
    lease = await book.take("a", 0)
    assert lease is not None

    book.finish("a", lease.id, error="out of memory")

    assert await book.take("a", 0) is None
    assert book.devices()[0].status == "resting"
    clock.now += 31
    book.seen("a")
    assert await book.take("a", 0) is not None


async def test_a_waiting_device_gets_a_job_as_soon_as_it_comes(book: LeaseBook) -> None:
    book.join("a", "laptop", "", device(), local=False)
    waiting = asyncio.create_task(book.take("a", 5))
    await asyncio.sleep(0)

    book.submit("t1", CODE, "job")
    lease = await asyncio.wait_for(waiting, timeout=1)

    assert lease is not None and lease.ticket.label == "t1"
