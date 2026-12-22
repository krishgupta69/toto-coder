"""The coordinator: hands out jobs to the devices paired with it, over the local network.

`toto serve` runs it so devices can pair and fetch models. `toto run --devices` and
`toto bench --devices` run it for as long as they take, so the devices that are paired and running
`toto worker` join in. This computer takes jobs from the same board as every other device.

Every request except /pair must be signed with the device's key (see `auth.py`), and every reply is
signed back. Bodies are read with a size limit before anything else looks at them.
"""

import asyncio
import base64
import contextlib
import io
import ipaddress
import json
import logging
import os
import socket
import ssl
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ValidationError

from toto import __version__, hardware
from toto import config as settings
from toto.config import GgufModel, TotoConfig
from toto.devices import DeviceError, LocalDevices
from toto.graph import Check
from toto.models.client import ModelError
from toto.models.manager import ModelManager, ModelManagerError
from toto.net.auth import (
    SIGNATURE_HEADER,
    TIME_HEADER,
    AuthError,
    NonceBook,
    check_request,
    new_key,
    read_claim,
    reply_signature,
)
from toto.net.leases import DeviceFailed, LeaseBook, Needs, NoDeviceError, job_loops
from toto.net.pairing import DeviceStore, PairingCode, PairingError, write_private
from toto.net.protocol import (
    Accepted,
    CheckJob,
    CodeJob,
    DeviceView,
    Heartbeat,
    HeartbeatReply,
    Lease,
    LeaseRequest,
    ModelOffer,
    ModelSummary,
    PairReply,
    PairRequest,
    Registration,
    ResultPost,
    Settings,
)
from toto.net.tls import TlsError, own_certificate
from toto.sandbox import CheckResult, SandboxError, pack_project
from toto.worker import JobInput, JobResult

logger = logging.getLogger(__name__)

ADMIN = "admin"  # `toto devices` on this computer, with a key that changes every start
LOCAL = "local"
MAX_SMALL_BODY = 64 * 1024
MAX_RESULT_BODY = 4 * 1024 * 1024  # a diff or the end of a check's output
MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
PROMPT_OVERHEAD_CHARS = 3000  # instructions and answer format around a job's own text
# FastAPI can record traces, metrics and logs with OpenTelemetry. Nothing is installed to send
# them anywhere, but switch it all off so no setting on this computer can turn it on.
TELEMETRY_OFF: dict[str, Any] = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


class NetworkError(Exception):
    """The coordinator can't start or can't be reached. The message is written for the user."""


class Refused(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Caller:
    device: str
    name: str
    key: str
    signature: str


@dataclass(frozen=True)
class CheckWork:
    """A check waiting on the board. The project is only packed if another device takes it."""

    check: Check
    files: list[str]
    project: Path


class Coordinator:
    """The coordinator's state: paired devices, the pairing code and the job board."""

    def __init__(self, config: TotoConfig, folder: Path | None = None) -> None:
        self.config = config
        self.folder = folder or settings.user_config_dir() / "coordinator"
        self.store = DeviceStore(self.folder / "devices.json", device_name(config))
        self.pairing = PairingCode()
        self.book = LeaseBook(config.network.lease_timeout_s, config.network.heartbeat_s)
        self.nonces = NonceBook()
        self.admin_key = new_key()
        self.on_paired: Callable[[str], None] = lambda name: None

    def authenticate(self, method: str, path: str, header: str | None, body: bytes) -> Caller:
        claim = read_claim(header)
        if claim.device == ADMIN:
            key, name = self.admin_key, ADMIN
        else:
            paired = self.store.get(claim.device)
            if paired is None:
                self.book.forget(claim.device)
                raise AuthError("This device isn't paired with this coordinator.")
            key, name = paired.key, paired.name
        check_request(key, claim, method, path, body)
        self.nonces.check(claim, time.time())  # only after the signature, so junk isn't kept
        return Caller(claim.device, name, key, claim.signature)


def create_app(coordinator: Coordinator) -> FastAPI:
    """The HTTP API. Bodies are read by hand, so size limits apply before anything is parsed."""
    app = FastAPI(
        title="TOTO coordinator",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        telemetry=TELEMETRY_OFF,  # type: ignore[call-arg]
    )
    book = coordinator.book

    @app.exception_handler(Refused)
    async def refused(request: Request, error: Exception) -> Response:
        status = error.status if isinstance(error, Refused) else 500
        headers = {TIME_HEADER: f"{time.time():.3f}"}
        return JSONResponse({"detail": str(error)}, status_code=status, headers=headers)

    async def signed_in(
        request: Request, limit: int = MAX_SMALL_BODY, admin: bool = False
    ) -> tuple[Caller, bytes]:
        """Who sent this request, after checking its signature. `admin`: `toto devices` may too."""
        body = await read_body(request, limit)
        try:
            caller = coordinator.authenticate(
                request.method, request.url.path, request.headers.get("authorization"), body
            )
        except AuthError as error:
            raise Refused(401, str(error)) from error
        if caller.device == ADMIN:
            if not admin:
                raise Refused(403, "This key only lists devices.")
        else:
            book.seen(caller.device, caller.name, request.client.host if request.client else "")
        return caller, body

    @app.post("/pair")
    async def pair(request: Request) -> Response:
        ask = parse(PairRequest, await read_body(request, MAX_SMALL_BODY))
        try:
            coordinator.pairing.use(ask.code)
        except PairingError as error:
            raise Refused(error.status, str(error)) from error
        device = coordinator.store.add(ask.name)
        coordinator.on_paired(device.name)
        reply = PairReply(
            device_id=device.id,
            key=device.key,
            coordinator_id=coordinator.store.coordinator_id,
            coordinator_name=coordinator.store.coordinator_name,
            time=time.time(),
        )
        return JSONResponse(reply.model_dump())

    @app.post("/register")
    async def register(request: Request) -> Response:
        caller, body = await signed_in(request)
        registration = parse(Registration, body)
        address = request.client.host if request.client else ""
        book.join(caller.device, caller.name, address, registration, local=False)
        logger.info("%s joined: %s", caller.name, ", ".join(registration.roles))
        settings = Settings(heartbeat_s=book.heartbeat_s, lease_timeout_s=book.lease_timeout_s)
        return signed(caller, settings)

    @app.post("/lease")
    async def lease(request: Request) -> Response:
        caller, body = await signed_in(request)
        ask = parse(LeaseRequest, body)
        if not book.is_registered(caller.device):
            raise Refused(409, "Register first.")
        granted = await book.take(caller.device, ask.wait_s)
        if granted is None:
            return signed(caller, None, status=204)
        if await request.is_disconnected():
            book.give_back(granted.id)
            return signed(caller, None, status=204)
        try:
            job = await to_wire(granted.ticket.job)
        except SandboxError as error:
            book.finish(caller.device, granted.id, error=str(error))
            return signed(caller, None, status=204)
        reply = Lease(lease_id=granted.id, job=job, lease_timeout_s=book.lease_timeout_s)
        return signed(caller, reply)

    @app.post("/result")
    async def result(request: Request) -> Response:
        caller, body = await signed_in(request, MAX_RESULT_BODY)
        post = parse(ResultPost, body)
        answer = post.done.result if post.done else None
        error = post.error or (None if post.done else "It sent neither an answer nor an error.")
        accepted = book.finish(caller.device, post.lease_id, answer, error)
        return signed(caller, Accepted(accepted=accepted))

    @app.post("/heartbeat")
    async def heartbeat(request: Request) -> Response:
        caller, body = await signed_in(request)
        beat = parse(Heartbeat, body)
        return signed(caller, HeartbeatReply(drop=book.heartbeat(caller.device, beat.lease_ids)))

    @app.get("/devices")
    async def devices(request: Request) -> Response:
        caller, _ = await signed_in(request, admin=True)
        return signed(caller, [view.model_dump() for view in all_devices(coordinator)])

    @app.get("/models")
    async def models(request: Request) -> Response:
        caller, _ = await signed_in(request)
        offers = [model_offer(coordinator.config, name) for name in coordinator.config.models]
        return signed(caller, [offer.model_dump() for offer in offers])

    @app.get("/models/{name}")
    async def model_file(name: str, request: Request) -> Response:
        """A model file from the coordinator's cache, found by its name in toto.toml only."""
        caller, _ = await signed_in(request)
        if name not in coordinator.config.models:
            raise Refused(404, f"This coordinator has no model called '{name}'.")
        offer = model_offer(coordinator.config, name)
        if not offer.available:
            return signed(caller, offer)  # an Ollama model to pull, or a file it hasn't got
        path = ModelManager(coordinator.config).gguf_path(name)
        return FileResponse(path, media_type="application/octet-stream")

    return app


def signed(caller: Caller, payload: BaseModel | list[Any] | None, status: int = 200) -> Response:
    """A reply only the coordinator the device paired with could have made."""
    if isinstance(payload, BaseModel):
        body = payload.model_dump_json().encode()
    elif payload is None:
        body = b""
    else:
        body = JSONResponse(payload).body
    now = f"{time.time():.3f}"
    signature = reply_signature(caller.key, caller.signature, status, now, body)
    headers = {SIGNATURE_HEADER: signature, TIME_HEADER: now}
    media = "application/json" if body else None
    return Response(body, status_code=status, headers=headers, media_type=media)


async def read_body(request: Request, limit: int) -> bytes:
    """The request's body, refused as soon as it is longer than `limit`."""
    declared = request.headers.get("content-length")
    if declared and (not declared.isdigit() or int(declared) > limit):
        raise Refused(413, f"Requests here can be at most {limit} bytes.")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise Refused(413, f"Requests here can be at most {limit} bytes.")
        chunks.append(chunk)
    return b"".join(chunks)


M = TypeVar("M", bound=BaseModel)


def parse(model: type[M], body: bytes) -> M:
    try:
        return model.model_validate_json(body)
    except ValidationError as error:
        problem = error.errors()[0]
        where = ".".join(str(part) for part in problem["loc"]) or "body"
        raise Refused(422, f"{where}: {problem['msg']}") from error


async def to_wire(job: Any) -> CodeJob | CheckJob:
    if isinstance(job, CheckWork):
        archive = await asyncio.to_thread(pack_archive, job.project)
        return CheckJob(check=job.check, files=job.files, archive=archive)
    assert isinstance(job, CodeJob)
    return job


def pack_archive(project: Path) -> str:
    """The project as a gzipped tar in base64, for a test runner on another device."""
    buffer = io.BytesIO()
    pack_project(project, buffer, compress=True)
    data = buffer.getvalue()
    if len(data) > MAX_ARCHIVE_BYTES:
        raise SandboxError("The project is too big to send to another device for its check.")
    return base64.b64encode(data).decode("ascii")


def all_devices(coordinator: Coordinator) -> list[DeviceView]:
    """Every device that is or was here since the coordinator started, and every paired one."""
    views = coordinator.book.devices()
    here = {view.id for view in views}
    views += [
        DeviceView(
            id=device.id,
            name=device.name,
            address="",
            roles=[],
            model="",
            status="offline",
            jobs=[],
            last_seen_s=None,
        )
        for device in coordinator.store.all()
        if device.id not in here
    ]
    return views


def model_offer(config: TotoConfig, name: str) -> ModelOffer:
    entry = config.models[name]
    if not isinstance(entry, GgufModel):
        return ModelOffer(name=name, backend="ollama", model=entry.model, context=entry.context)
    try:
        path = ModelManager(config).gguf_path(name)
    except ModelManagerError:
        path = None
    return ModelOffer(
        name=name,
        backend="gguf",
        repo=entry.repo,
        file=entry.file,
        revision=entry.revision,
        sha256=entry.sha256,
        size=path.stat().st_size if path else 0,
        context=entry.context,
        available=path is not None,
    )


def device_name(config: TotoConfig) -> str:
    """How other devices see this one: the setting, or the computer's own name."""
    if config.network.name:
        return config.network.name
    name = "".join(c for c in socket.gethostname() if c.isalnum() or c in " .-_")[:40]
    return name or "toto"


# Where jobs go during a run


class NetworkDevices:
    """Puts a run's jobs on the board, where any device that fits them can take them."""

    def __init__(self, book: LeaseBook) -> None:
        self._book = book

    async def write(self, job: JobInput, context: str) -> tuple[JobResult, str]:
        wire = CodeJob(
            task=job.task,
            request=job.request,
            files=dict(job.files),
            earlier=list(job.earlier),
            feedback=job.feedback,
            attempt=job.attempt,
            context=context,
            profile=job.profile,
            review=job.review,
            past_mistakes=list(job.past_mistakes),
        )
        chars = (
            len(context)
            + len(job.request)
            + len(job.feedback)
            + sum(len(text) for text in job.earlier)
            + sum(len(text or "") for text in job.files.values())
            + len(job.review)
            + sum(len(text) for text in job.past_mistakes)
            + PROMPT_OVERHEAD_CHARS
        )
        label = f"{job.task.id} (try {job.attempt})"
        answer, device = await self._wait(label, Needs("code", job.task.specialist, chars), wire)
        if not isinstance(answer, JobResult):
            raise DeviceError(f"{device} sent the wrong kind of answer.")
        return answer, device

    async def check(self, check: Check, project: Path, files: Sequence[str]) -> CheckResult:
        label = f"check of {', '.join(files)}"
        work = CheckWork(check, list(files), project)
        answer, device = await self._wait(label, Needs("check"), work)
        if not isinstance(answer, CheckResult):
            raise DeviceError(f"{device} sent the wrong kind of answer.")
        return answer

    async def _wait(self, label: str, needs: Needs, job: Any) -> tuple[Any, str]:
        ticket = self._book.submit(label, needs, job)
        try:
            return await ticket.future
        except (NoDeviceError, DeviceFailed) as error:
            raise DeviceError(str(error)) from error
        finally:
            self._book.withdraw(ticket)


class LocalWorker:
    """This computer, taking jobs from the board like any other device."""

    def __init__(self, book: LeaseBook, here: LocalDevices, registration: Registration) -> None:
        self._book = book
        self._here = here
        self.registration = registration

    async def run(self) -> None:
        self._book.join(LOCAL, "this computer", "", self.registration, local=True)
        loops = [self._loop() for _ in range(job_loops(self.registration))]
        await asyncio.gather(*loops)

    async def _loop(self) -> None:
        while True:
            lease = await self._book.take(LOCAL, wait_s=self._book.heartbeat_s)
            if lease is None:
                continue
            try:
                answer = await self._do(lease.ticket.job)
            except (DeviceError, SandboxError, ModelManagerError) as error:
                self._book.finish(LOCAL, lease.id, error=str(error))
            except Exception as error:  # a bug: log it, and let the job fail like any other error
                logger.exception("This computer failed on %s", lease.ticket.label)
                self._book.finish(LOCAL, lease.id, error=f"{type(error).__name__}: {error}")
            else:
                self._book.finish(LOCAL, lease.id, answer)

    async def _do(self, job: Any) -> JobResult | CheckResult:
        if isinstance(job, CheckWork):
            return await self._here.check(job.check, job.project, job.files)
        assert isinstance(job, CodeJob)
        try:
            result, _ = await self._here.write(job.to_input(), job.context)
        except ModelError as error:
            raise DeviceError(str(error)) from error
        return result


def local_registration(config: TotoConfig, parallel: int) -> Registration:
    """What this computer offers its own coordinator."""
    report = hardware.scan()
    role = "worker" if "worker" in config.models else "planner"
    entry = config.models.get(role)
    return Registration(
        name="this computer",
        os=report.os,
        cpu_cores=report.cpu_cores,
        ram_gb=report.ram_gb,
        gpus=report.gpus,
        roles=list(dict.fromkeys(config.network.roles)),
        specialists=config.network.specialists,
        model=ModelSummary(name=_model_name(entry), context=entry.context) if entry else None,
        sandbox=config.sandbox,
        slots=parallel,
        toto_version=__version__,
    )


def _model_name(entry: Any) -> str:
    return entry.model if hasattr(entry, "model") else entry.file


# Starting and stopping


def lan_address() -> str:
    """This computer's address on the local network: the one its default route goes through.

    A UDP socket that is "connected" sends nothing; the operating system only picks the route. The
    address is in a private range, so no packet could leave the local network anyway.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("10.254.254.254", 9))
            return str(probe.getsockname()[0])
        except OSError:
            return "127.0.0.1"


def bind_address(config: TotoConfig) -> str:
    """The address to listen on. Only a private network address, unless the user chose one."""
    if config.network.host:
        return config.network.host
    address = lan_address()
    ip = ipaddress.ip_address(address)
    if ip.is_loopback:
        logger.warning("No local network found, so only this computer can connect.")
    elif not (ip.is_private or ip.is_link_local):
        raise NetworkError(
            f"This computer's address {address} isn't on a private network, so TOTO won't listen "
            "on it. Set [network] host in your toto.toml if you're sure."
        )
    return address


class _Server(uvicorn.Server):
    """Uvicorn, without taking over Ctrl+C: stopping is up to the command that started it."""

    @contextlib.contextmanager
    def capture_signals(self) -> Any:
        yield


@dataclass
class Running:
    """A coordinator that is up, and how to reach it."""

    coordinator: Coordinator
    url: str
    devices: NetworkDevices
    certificate: str


@contextlib.asynccontextmanager
async def serving(
    config: TotoConfig,
    *,
    here: LocalDevices | None = None,
    parallel: int = 2,
    host: str | None = None,
    port: int | None = None,
    folder: Path | None = None,
    announce: bool = True,
) -> AsyncIterator[Running]:
    """Run the coordinator until the block ends. With `here`, this computer takes jobs too."""
    coordinator = Coordinator(config, folder)
    try:
        identity, certificate = own_certificate(coordinator.folder)
    except TlsError as error:
        raise NetworkError(str(error)) from error
    host = host or bind_address(config)
    port = config.network.port if port is None else port
    listener = _listen(host, port)
    url = f"https://{_url_host(host)}:{listener.getsockname()[1]}"
    options = uvicorn.Config(
        create_app(coordinator),
        log_level="warning",
        access_log=False,
        lifespan="off",
        server_header=False,
        ssl_certfile=identity,
    )
    options.load()
    assert options.ssl is not None  # set because there is a certificate
    options.ssl.minimum_version = ssl.TLSVersion.TLSv1_3
    server = _Server(options)
    tasks = [asyncio.create_task(server.serve(sockets=[listener]), name="coordinator")]
    tasks.append(asyncio.create_task(_sweep(coordinator.book), name="sweeper"))
    if here is not None:
        worker = LocalWorker(coordinator.book, here, local_registration(config, parallel))
        tasks.append(asyncio.create_task(worker.run(), name="this computer"))
    announcement = None
    state = coordinator.folder / "server.json"
    try:
        while not server.started:
            if tasks[0].done():
                raise NetworkError(f"The coordinator couldn't start on {url}.")
            await asyncio.sleep(0.02)
        write_private(state, _state(url, coordinator))
        if announce:
            from toto.net.discovery import Announcement  # noqa: PLC0415 - zeroconf is slow to load

            announcement = await Announcement.start(coordinator, host, listener.getsockname()[1])
        yield Running(coordinator, url, NetworkDevices(coordinator.book), certificate)
    finally:
        if announcement:
            await announcement.stop()
        state.unlink(missing_ok=True)
        server.should_exit = True
        for task in tasks[1:]:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        listener.close()


def _listen(host: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    listener = socket.socket(family, socket.SOCK_STREAM)
    if os.name != "nt":  # on Windows this would let another program take the same port
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((host, port))
    except OSError as error:
        listener.close()
        raise NetworkError(
            f"Can't listen on {host}:{port}: {error.strerror or error}. If `toto serve` is "
            "already running, stop it first: runs with --devices start their own coordinator."
        ) from error
    listener.listen(64)
    listener.setblocking(False)
    return listener


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host


def _state(url: str, coordinator: Coordinator) -> str:
    return json.dumps({"url": url, "pid": os.getpid(), "admin_key": coordinator.admin_key})


async def _sweep(book: LeaseBook) -> None:
    while True:
        await asyncio.sleep(book.heartbeat_s / 2)
        book.sweep()
