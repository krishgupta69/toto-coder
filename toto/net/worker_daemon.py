"""`toto worker`: join a coordinator and do jobs for it with this device's own model and sandbox.

The worker pairs once with the code from the coordinator's screen, then registers what it can do
and keeps asking for jobs. While it works it sends a heartbeat every few seconds; if the coordinator
takes a job back, the worker drops it. If the coordinator goes away, the worker waits and tries
again, so it joins whichever run starts next. It only accepts replies signed with its own key, so a
fake coordinator on the same Wi-Fi can't hand it jobs.
"""

import asyncio
import base64
import contextlib
import io
import json
import logging
import platform
import tarfile
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from toto import __version__, hardware
from toto.config import TotoConfig
from toto.models.client import ModelClient, ModelError
from toto.net.auth import SIGNATURE_HEADER, TIME_HEADER, AuthError, check_reply, sign_request
from toto.net.leases import job_loops
from toto.net.pairing import Pairing, PairingStore
from toto.net.protocol import (
    Accepted,
    CheckDone,
    CheckJob,
    CodeDone,
    CodeJob,
    Heartbeat,
    HeartbeatReply,
    Lease,
    LeaseRequest,
    ModelSummary,
    PairReply,
    PairRequest,
    Registration,
    ResultPost,
    Role,
    Settings,
)
from toto.net.tls import is_wrong_certificate, trust_only
from toto.sandbox import MAX_PROJECT_MB, SandboxError, SandboxMode, run_check
from toto.worker import run_job

logger = logging.getLogger(__name__)

MAX_REPLY_BYTES = 64 * 1024 * 1024
LEASE_WAIT_S = 20
RETRY_WAITS_S = (1, 2, 5, 10)
SEND_TRIES = 5
REQUEST_TIMEOUT_S = 30

M = TypeVar("M", bound=BaseModel)


class CoordinatorGone(Exception):
    """The coordinator can't be reached right now."""


class Unpaired(Exception):
    """The coordinator doesn't know this device any more, or pairing failed."""


class Rejected(Exception):
    """The coordinator refused a request."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class CoordinatorClient:
    """Signed requests to one coordinator, and checked replies."""

    def __init__(self, url: str, device_id: str, key: str, http: httpx.AsyncClient) -> None:
        self.url = url.rstrip("/")
        self._device = device_id
        self._key = key
        self._http = http
        self._clock_offset = 0.0  # the coordinator's clock minus ours

    async def call(
        self, method: str, path: str, message: BaseModel | None, reply: type[M]
    ) -> M | None:
        """Send a signed request. Returns the checked reply, or None for "nothing now" (204)."""
        body = message.model_dump_json().encode() if message else b""
        for attempt in range(2):
            at = int(time.time() + self._clock_offset)
            header, signature = sign_request(self._key, self._device, method, path, body, at)
            status, content, headers = await self._send(method, path, body, header)
            if status == 401 and attempt == 0 and self._clock_was_off(headers, content):
                continue  # try once more with the coordinator's time
            break
        if status == 401:
            raise Unpaired(_detail(content))
        if status >= 400:
            raise Rejected(status, _detail(content))
        try:
            check_reply(
                self._key,
                signature,
                status,
                headers.get(TIME_HEADER, ""),
                content,
                headers.get(SIGNATURE_HEADER, ""),
            )
        except AuthError as error:
            raise Unpaired(str(error)) from error
        self._learn_clock(headers.get(TIME_HEADER, ""))
        if status == 204:
            return None
        try:
            return reply.model_validate_json(content)
        except ValidationError as error:
            raise Rejected(status, f"The coordinator sent something unexpected: {error}") from error

    async def _send(
        self, method: str, path: str, body: bytes, header: str
    ) -> tuple[int, bytes, httpx.Headers]:
        headers = {"Authorization": header, "Content-Type": "application/json"}
        try:
            async with self._http.stream(
                method, self.url + path, content=body, headers=headers
            ) as response:
                content = await _read_capped(response)
                return response.status_code, content, response.headers
        except httpx.TransportError as error:
            raise _gone(self.url, error) from error

    def _clock_was_off(self, headers: httpx.Headers, content: bytes) -> bool:
        if "clock" not in _detail(content):
            return False
        return self._learn_clock(headers.get(TIME_HEADER, ""))

    def _learn_clock(self, value: str) -> bool:
        try:
            self._clock_offset = float(value) - time.time()
        except ValueError:
            return False
        return True


async def pair(
    url: str, code: str, name: str, store: PairingStore, certificate: str
) -> tuple[Pairing, str]:
    """Join a coordinator with the code on its screen, and remember its certificate and the key.

    The code only goes to the holder of `certificate`, which the person compared with the
    coordinator's screen.
    """
    body = PairRequest(code=code, name=name).model_dump_json().encode()
    try:
        async with (
            http_client(certificate) as http,
            http.stream("POST", url.rstrip("/") + "/pair", content=body, headers=_JSON) as response,
        ):
            content = await _read_capped(response)
    except httpx.TransportError as error:
        raise _gone(url, error) from error
    if response.status_code != 200:
        raise Unpaired(_detail(content))
    reply = PairReply.model_validate_json(content)
    pairing = Pairing(
        coordinator_id=reply.coordinator_id,
        coordinator_name=reply.coordinator_name,
        url=url.rstrip("/"),
        device_id=reply.device_id,
        certificate=certificate,
    )
    store.save(pairing, reply.key)
    return pairing, reply.key


class WorkerDaemon:
    """Takes jobs from one coordinator until stopped."""

    def __init__(
        self,
        registration: Registration,
        client: ModelClient | None,
        sandbox: SandboxMode | None,
        on_status: Callable[[str], None] = lambda line: None,
    ) -> None:
        self.registration = registration
        self._client = client
        self._sandbox = sandbox
        self._say = on_status
        self._working: dict[str, asyncio.Task[ResultPost]] = {}
        self._dropped: set[str] = set()
        self._seen: set[str] = set()

    async def run(self, coordinator: CoordinatorClient) -> None:
        """Work until cancelled. Waits and tries again whenever the coordinator is away."""
        waits = iter(RETRY_WAITS_S)
        away = False
        while True:
            try:
                settings = await coordinator.call("POST", "/register", self.registration, Settings)
                assert settings is not None
                if away:
                    self._say("Back with the coordinator.")
                away = False
                waits = iter(RETRY_WAITS_S)
                await self._work(coordinator, settings)
            except (CoordinatorGone, Rejected) as error:
                if isinstance(error, Rejected) and error.status < 500:
                    raise  # it understood and said no: trying again won't change that
                if not away:
                    self._say(f"Can't reach the coordinator ({error}). Trying again...")
                away = True
                await asyncio.sleep(next(waits, RETRY_WAITS_S[-1]))

    async def _work(self, coordinator: CoordinatorClient, settings: Settings) -> None:
        """Ask for jobs and send heartbeats until one of them fails."""
        loops = [self._take_jobs(coordinator) for _ in range(job_loops(self.registration))]
        tasks = [asyncio.create_task(job) for job in loops]
        tasks.append(asyncio.create_task(self._heartbeats(coordinator, settings)))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for task in done:
                task.result()  # raises what stopped it
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for job in self._working.values():
                job.cancel()

    async def _take_jobs(self, coordinator: CoordinatorClient) -> None:
        while True:
            try:
                lease = await coordinator.call(
                    "POST", "/lease", LeaseRequest(wait_s=LEASE_WAIT_S), Lease
                )
            except Rejected as error:
                if error.status == 409:  # the coordinator restarted: register again
                    raise CoordinatorGone("It asked this device to register again.") from error
                raise
            if lease is None or lease.lease_id in self._seen:
                continue
            self._seen.add(lease.lease_id)
            self._say(f"Got {_describe(lease)}")
            job = asyncio.create_task(self._do(lease))
            self._working[lease.lease_id] = job
            try:
                post = await job
            except asyncio.CancelledError:
                if lease.lease_id not in self._dropped:
                    raise  # this loop is being stopped, not just the job
                self._say(f"The coordinator took {lease.lease_id} back.")
                continue
            finally:
                self._working.pop(lease.lease_id, None)
            await self._send_result(coordinator, post)

    async def _send_result(self, coordinator: CoordinatorClient, post: ResultPost) -> None:
        for wait in (*RETRY_WAITS_S[: SEND_TRIES - 1], None):
            try:
                await coordinator.call("POST", "/result", post, Accepted)
                self._say("Sent the answer." if post.done else f"Couldn't do it: {post.error}")
                return
            except CoordinatorGone:
                if wait is None:
                    raise
                await asyncio.sleep(wait)

    async def _heartbeats(self, coordinator: CoordinatorClient, settings: Settings) -> None:
        while True:
            beat = Heartbeat(lease_ids=list(self._working))
            reply = await coordinator.call("POST", "/heartbeat", beat, HeartbeatReply)
            for lease_id in reply.drop if reply else []:
                self._dropped.add(lease_id)
                if lease_id in self._working:
                    self._working[lease_id].cancel()
            await asyncio.sleep(settings.heartbeat_s)

    async def _do(self, lease: Lease) -> ResultPost:
        try:
            if isinstance(lease.job, CodeJob):
                return ResultPost(lease_id=lease.lease_id, done=await self._write(lease.job))
            return ResultPost(lease_id=lease.lease_id, done=await self._check(lease.job))
        except (ModelError, SandboxError) as error:
            return ResultPost(lease_id=lease.lease_id, error=str(error)[:2000])

    async def _write(self, job: CodeJob) -> CodeDone:
        if self._client is None:
            raise ModelError("This device has no model, so it can't write code.")
        return CodeDone(result=await run_job(job.to_input(), job.context, self._client))

    async def _check(self, job: CheckJob) -> CheckDone:
        if self._sandbox is None:
            raise SandboxError("This device has no sandbox, so it can't run checks.")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            project = Path(folder) / "project"
            await asyncio.to_thread(unpack_archive, job.archive, project)
            result = await run_check(job.check, project, job.files, self._sandbox)
        return CheckDone(result=result)


def unpack_archive(archive: str, folder: Path) -> None:
    """Unpack a project sent by the coordinator. Only plain files and folders, inside `folder`."""
    try:
        data = base64.b64decode(archive, validate=True)
    except ValueError as error:
        raise SandboxError("The project sent for this check isn't readable.") from error
    folder.mkdir(parents=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            members = tar.getmembers()
            if sum(member.size for member in members) > MAX_PROJECT_MB * 1024**2:
                raise SandboxError(f"The project sent for this check is over {MAX_PROJECT_MB} MB.")
            if not all(member.isfile() or member.isdir() for member in members):
                raise SandboxError("The project sent for this check has links or devices in it.")
            # The "data" filter keeps every file inside `folder`: it refuses "..", strips a
            # leading "/" and refuses names that are still absolute, like C:/...
            tar.extractall(folder, members=members, filter="data")
    except (tarfile.TarError, EOFError, OSError) as error:
        raise SandboxError(f"The project sent for this check can't be unpacked: {error}") from error


def registration(
    config: TotoConfig,
    name: str,
    roles: list[Role],
    has_model: bool,
    sandbox: SandboxMode | None,
) -> Registration:
    """What this device can do, from its hardware scan and its own settings."""
    report = hardware.scan()
    entry = config.models.get("worker") or config.models.get("planner")
    model = None
    if has_model and entry is not None:
        label = getattr(entry, "model", None) or getattr(entry, "file", "")
        model = ModelSummary(name=label, context=entry.context)
    return Registration(
        name=name,
        os=report.os or platform.system(),
        cpu_cores=report.cpu_cores,
        ram_gb=report.ram_gb,
        gpus=report.gpus,
        roles=roles,
        specialists=config.network.specialists,
        model=model,
        sandbox=sandbox,
        slots=config.network.slots,
        toto_version=__version__,
    )


def http_client(certificate: str) -> httpx.AsyncClient:
    """Talks only to the holder of this certificate, never through a proxy from the environment."""
    timeout = httpx.Timeout(REQUEST_TIMEOUT_S + LEASE_WAIT_S, connect=5)
    return httpx.AsyncClient(
        verify=trust_only(certificate), timeout=timeout, trust_env=False, follow_redirects=False
    )


def _gone(url: str, error: httpx.TransportError) -> CoordinatorGone:
    if is_wrong_certificate(error):
        return CoordinatorGone(
            f"{url}: another computer answered. Its certificate isn't the one this device paired "
            "with. If you set the coordinator up again, delete this device's pairing.json and "
            "pair again"
        )
    return CoordinatorGone(f"{url}: {error or type(error).__name__}")


async def _read_capped(response: httpx.Response) -> bytes:
    chunks, size = [], 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > MAX_REPLY_BYTES:
            raise Rejected(413, "The coordinator sent more than a worker accepts.")
        chunks.append(chunk)
    return b"".join(chunks)


def _detail(content: bytes) -> str:
    with contextlib.suppress(ValueError):
        data: Any = json.loads(content)
        if isinstance(data, dict) and isinstance(data.get("detail"), str):
            return str(data["detail"])[:500]
    return content[:200].decode("utf-8", "replace") or "no reason given"


def _describe(lease: Lease) -> str:
    if isinstance(lease.job, CodeJob):
        return f"job {lease.job.task.id}: {lease.job.task.title}"
    return f"a check ({lease.job.check.type})"


_JSON = {"Content-Type": "application/json"}
