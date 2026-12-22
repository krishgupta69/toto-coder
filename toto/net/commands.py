"""What `toto serve`, `toto worker`, `toto devices` and the --devices option do.

The command line in `toto/cli.py` only reads options and prints; the work happens here.
"""

import asyncio
import contextlib
import logging
import sys
import threading
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
from pydantic import RootModel

from toto import config as settings
from toto.config import GgufModel, ModelEntry, OllamaModel, TotoConfig
from toto.devices import LocalDevices
from toto.models.client import ModelClient
from toto.models.manager import ModelManager, ModelManagerError, make_client
from toto.net.auth import sign_request
from toto.net.coordinator import ADMIN, NetworkError, Running, serving
from toto.net.discovery import Found, find_coordinators
from toto.net.pairing import DeviceStore, Pairing, PairingCode, PairingStore, read_json
from toto.net.protocol import DeviceView, ModelOffer, Role
from toto.net.tls import (
    TlsError,
    coordinator_url,
    fingerprint,
    own_certificate,
    server_certificate,
    trust_only,
)
from toto.net.worker_daemon import (
    CoordinatorClient,
    CoordinatorGone,
    Rejected,
    Unpaired,
    WorkerDaemon,
    http_client,
    pair,
    registration,
)
from toto.report import RunReport
from toto.run import run
from toto.sandbox import SandboxError, SandboxMode, ensure_ready

logger = logging.getLogger(__name__)

Say = Callable[[str], None]
# With devices, the board decides how much runs at once, so the scheduler only keeps files apart.
JOBS_AT_ONCE_WITH_DEVICES = 32
CODE_HINT = "(works once, for 5 minutes)"


def coordinator_folder() -> Path:
    return settings.user_config_dir() / "coordinator"


def worker_folder() -> Path:
    return settings.user_config_dir() / "worker"


# toto serve


async def serve(config: TotoConfig, say: Say) -> None:
    """Keep the coordinator up so devices can pair, fetch models and show in `toto devices`."""
    async with serving(config) as running:
        coordinator = running.coordinator
        name = coordinator.store.coordinator_name
        say(f"TOTO coordinator '{name}' is listening at {running.url}")
        say(f"Its fingerprint: {fingerprint(running.certificate)}")
        say(
            f"On another device on this Wi-Fi, run: toto worker   (or: --coordinator {running.url})"
        )
        _show_code(coordinator.pairing, say)

        def paired(device: str) -> None:
            say(f"Paired with {device}. Press Enter for a code for another device.")

        coordinator.on_paired = paired
        async for _ in _lines():
            _show_code(coordinator.pairing, say)


def _show_code(pairing: PairingCode, say: Say) -> None:
    say(f"Pairing code: {pairing.new()}   {CODE_HINT}")


async def _lines() -> Any:
    """Each line typed in the terminal. A thread reads them, as a terminal can't be awaited."""
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue[str | None] = asyncio.Queue()

    def read() -> None:
        for line in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        loop.call_soon_threadsafe(lines.put_nowait, None)

    # A daemon thread: it must not keep TOTO running after Ctrl+C.
    threading.Thread(target=read, daemon=True).start()
    while True:
        line = await lines.get()
        if line is None:  # no terminal to read from: keep serving until stopped
            await asyncio.Event().wait()
        yield line


# runs with --devices


async def run_with_devices(
    request: str, repo: Path, config: TotoConfig, parallel: int, say: Say
) -> RunReport:
    """One run on this computer and every paired device that is running `toto worker`."""
    worker = make_client(config, "worker" if "worker" in config.models else "planner")
    async with devices_up(config, worker, parallel, say) as running:
        return await run(
            request,
            repo,
            config,
            parallel=JOBS_AT_ONCE_WITH_DEVICES,
            on_progress=say,
            worker=worker,
            devices=running.devices,
        )


@contextlib.asynccontextmanager
async def devices_up(
    config: TotoConfig, worker: ModelClient, parallel: int, say: Say
) -> AsyncIterator[Running]:
    """Start the coordinator, with this computer taking jobs too, and say where it is."""
    here = LocalDevices(worker, config.sandbox)
    async with serving(config, here=here, parallel=parallel) as running:
        say(f"Coordinator at {running.url}. Paired devices running `toto worker` join in.")
        yield running


# toto worker


async def work(
    config: TotoConfig,
    *,
    url: str,
    name: str,
    roles: list[Role],
    model: str,
    say: Say,
    ask_code: Callable[[], str],
    choose: Callable[[list[Found]], Found],
) -> None:
    """Pair if needed, then do jobs for the coordinator until stopped."""
    store = PairingStore(worker_folder())
    loaded = store.load()
    sandbox = _usable_sandbox(config, roles, say)
    found = await _find(url, loaded, say, choose)
    other = found.coordinator_id and loaded and found.coordinator_id != loaded[0].coordinator_id
    if loaded is None or other:
        pairing, key = await _pair(found, name, store, say, ask_code)
    else:
        pairing, key = loaded
        if found.url != pairing.url:
            store.update_url(found.url)
            pairing = pairing.model_copy(update={"url": found.url})
    async with http_client(pairing.certificate) as http:
        coordinator = CoordinatorClient(found.url, pairing.device_id, key, http)
        client = None
        if "coder" in roles:
            config = await _model_config(config, coordinator, pairing, key, model, say)
            client = make_client(config, "worker" if "worker" in config.models else "planner")
        has_model = client is not None
        roles = [role for role in roles if role != "coder" or has_model]
        roles = [role for role in roles if role != "test-runner" or sandbox is not None]
        if not roles:
            raise NetworkError("This device has nothing to offer: no model and no sandbox.")
        info = registration(config, name, roles, has_model, sandbox)
        say(f"Working for '{pairing.coordinator_name}' as {' and '.join(roles)}. Ctrl+C stops.")
        try:
            await WorkerDaemon(info, client, sandbox, say).run(coordinator)
        except Unpaired as error:
            store.forget()
            raise NetworkError(
                f"The coordinator refused this device ({error}). Run `toto worker` again to pair."
            ) from error
        except Rejected as error:
            raise NetworkError(f"The coordinator said no: {error}") from error


async def _pair(
    found: Found, name: str, store: PairingStore, say: Say, ask_code: Callable[[], str]
) -> tuple[Pairing, str]:
    """Pair with a coordinator after the person has compared its fingerprint."""
    try:
        certificate = await asyncio.to_thread(server_certificate, found.url)
        where = f"'{found.name}' at {found.url}" if found.name else found.url
        say(f"Pairing with {where}.")
        say(f"Its fingerprint: {fingerprint(certificate)}")
        say("Check that the coordinator's screen shows the same fingerprint, then type the code.")
        pairing, key = await pair(found.url, ask_code(), name, store, certificate)
    except (TlsError, Unpaired, CoordinatorGone) as error:
        raise NetworkError(f"Pairing didn't work: {error}") from error
    say(f"Paired with '{pairing.coordinator_name}'.")
    return pairing, key


def _usable_sandbox(config: TotoConfig, roles: list[Role], say: Say) -> SandboxMode | None:
    if "test-runner" not in roles:
        return None
    try:
        ensure_ready(config.sandbox)
    except SandboxError as error:
        say(f"No checks on this device: {error}")
        return None
    return config.sandbox


async def _find(
    url: str, loaded: tuple[Pairing, str] | None, say: Say, choose: Callable[[list[Found]], Found]
) -> Found:
    """The coordinator to work for: the one given, the one paired with, or one on the Wi-Fi."""
    if url:
        return Found(loaded[0].coordinator_id if loaded else "", "", coordinator_url(url))
    say("Looking for a coordinator on this Wi-Fi...")
    found = await find_coordinators()
    if loaded:
        pairing = loaded[0]
        same = [item for item in found if item.coordinator_id == pairing.coordinator_id]
        if same:
            return same[0]
        return Found(pairing.coordinator_id, pairing.coordinator_name, pairing.url)
    if not found:
        raise NetworkError(
            "No coordinator found on this Wi-Fi. Start `toto serve` on your main computer, or "
            "pass its address: toto worker --coordinator https://IP:PORT"
        )
    return found[0] if len(found) == 1 else choose(found)


async def _model_config(
    config: TotoConfig,
    coordinator: CoordinatorClient,
    pairing: Pairing,
    key: str,
    wanted: str,
    say: Say,
) -> TotoConfig:
    """This device's own model, or else one the coordinator offers, fetched over the Wi-Fi."""
    if not wanted and ("worker" in config.models or "planner" in config.models):
        return config
    try:
        offers = await coordinator.call("GET", "/models", None, _Offers)
    except CoordinatorGone as error:
        raise NetworkError(
            f"This device has no model of its own, and the coordinator can't be asked: {error}"
        ) from error
    by_name = {offer.name: offer for offer in (offers.root if offers else [])}
    name = wanted or next((n for n in ("worker", "planner") if n in by_name), "")
    if name not in by_name:
        raise NetworkError(
            f"The coordinator has no model called '{wanted or 'worker'}'. "
            f"It has: {', '.join(by_name) or 'none'}."
        )
    offer = by_name[name]
    entry = _entry(offer)
    adopted = config.model_copy(update={"models": {**config.models, "worker": entry}})
    say(f"Using the coordinator's '{name}' model: {offer.model or offer.file}")
    if offer.backend == "gguf" and offer.available:
        files = CoordinatorFiles(pairing, key, name)
        manager = ModelManager(adopted, files=files)
    else:
        manager = ModelManager(adopted)  # Ollama's registry, or Hugging Face for a file
    try:
        await asyncio.to_thread(manager.pull, "worker", lambda status, done: None)
    except ModelManagerError as error:
        raise NetworkError(f"Couldn't get the model: {error}") from error
    if isinstance(entry, GgufModel):
        path = ModelManager(adopted).gguf_path("worker")
        say(f"Start llama-server with this file, then point base_url at it: {path}")
    return adopted


class _Offers(RootModel[list[ModelOffer]]):
    pass


def _entry(offer: ModelOffer) -> ModelEntry:
    if offer.backend == "ollama":
        return OllamaModel(backend="ollama", model=offer.model, context=offer.context or 8192)
    return GgufModel(
        backend="gguf",
        repo=offer.repo,
        file=offer.file,
        revision=offer.revision,
        sha256=offer.sha256,
        context=offer.context or 8192,
    )


class CoordinatorFiles:
    """Model files from the coordinator instead of the internet. The sha256 is still checked."""

    def __init__(self, pairing: Pairing, key: str, name: str) -> None:
        self._pairing = pairing
        self._key = key
        self._name = name

    def size(self, entry: GgufModel) -> int:
        return 0  # unknown until it arrives; the cache limit is checked against the file itself

    def download(self, entry: GgufModel, folder: Path) -> Path:
        path = f"/models/{self._name}"
        header, _ = sign_request(self._key, self._pairing.device_id, "GET", path, b"")
        url = self._pairing.url + path
        target = folder / Path(entry.file).name
        timeout = httpx.Timeout(None, connect=5)
        with (
            httpx.Client(
                verify=trust_only(self._pairing.certificate), timeout=timeout, trust_env=False
            ) as http,
            http.stream("GET", url, headers={"Authorization": header}) as response,
        ):
            kind = response.headers.get("content-type", "")
            if response.status_code != 200 or kind.startswith("application/json"):
                raise ModelManagerError(f"The coordinator didn't send {entry.file}.")
            with target.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        return target


# toto devices


async def list_devices() -> tuple[list[DeviceView], bool]:
    """The devices, and whether a coordinator is running here to say how they are."""
    state = read_json(coordinator_folder() / "server.json")
    if state:
        try:
            return await _ask_coordinator(str(state["url"]), str(state["admin_key"])), True
        except (CoordinatorGone, Rejected, Unpaired, TlsError, KeyError) as error:
            logger.info("The coordinator didn't answer: %s", error)
    devices_file = coordinator_folder() / "devices.json"
    if not devices_file.exists():
        return [], False
    paired = DeviceStore(devices_file, "toto").all()
    views = [
        DeviceView(
            id=d.id,
            name=d.name,
            address="",
            roles=[],
            model="",
            status="offline",
            jobs=[],
            last_seen_s=None,
        )
        for d in paired
    ]
    return views, False


async def _ask_coordinator(url: str, admin_key: str) -> list[DeviceView]:
    _, certificate = own_certificate(coordinator_folder())
    async with http_client(certificate) as http:
        client = CoordinatorClient(url, ADMIN, admin_key, http)
        reply = await client.call("GET", "/devices", None, _Views)
    return reply.root if reply else []


class _Views(RootModel[list[DeviceView]]):
    pass


def remove_device(id_or_name: str) -> list[str]:
    devices_file = coordinator_folder() / "devices.json"
    if not devices_file.exists():
        return []
    return [device.name for device in DeviceStore(devices_file, "toto").remove(id_or_name)]
