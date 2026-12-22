"""Encryption between devices: what someone on the same Wi-Fi can read, and who gets trusted."""

import asyncio
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from toto.config import TotoConfig
from toto.net import commands
from toto.net.coordinator import Running, serving
from toto.net.pairing import Pairing, PairingStore
from toto.net.protocol import Registration, Settings
from toto.net.tls import (
    TlsError,
    coordinator_url,
    fingerprint,
    own_certificate,
    server_certificate,
)
from toto.net.worker_daemon import CoordinatorClient, CoordinatorGone, http_client, pair

LAPTOP = Registration(
    name="laptop", os="test", cpu_cores=1, ram_gb=8, gpus=[], roles=["coder"], toto_version="t"
)


@pytest.fixture
async def running(tmp_path: Path) -> AsyncIterator[Running]:
    async with serving(
        TotoConfig(), host="127.0.0.1", port=0, folder=tmp_path / "coordinator", announce=False
    ) as up:
        yield up


async def test_someone_listening_on_the_wifi_learns_nothing(
    running: Running, tmp_path: Path
) -> None:
    heard = bytearray()
    port = urlsplit(running.url).port

    async def copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while data := await reader.read(65536):
            heard.extend(data)
            writer.write(data)
            await writer.drain()
        writer.close()

    async def pass_on(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        inward, outward = await asyncio.open_connection("127.0.0.1", port)
        await asyncio.gather(copy(reader, outward), copy(inward, writer), return_exceptions=True)

    code = running.coordinator.pairing.new()
    store = PairingStore(tmp_path / "w", use_keyring=False)
    async with await asyncio.start_server(pass_on, "127.0.0.1", 0) as listener:
        url = f"https://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        pairing, key = await pair(url, code, "laptop", store, running.certificate)
        async with http_client(pairing.certificate) as http:
            client = CoordinatorClient(url, pairing.device_id, key, http)
            assert await client.call("POST", "/register", LAPTOP, Settings)

    assert len(heard) > 1000  # it did all go past the listener
    for secret in (code, key, pairing.device_id, "laptop", "/register"):
        assert secret.encode() not in heard


async def test_a_worker_only_talks_to_the_coordinator_it_paired_with(
    running: Running, tmp_path: Path
) -> None:
    _, someone_else = own_certificate(tmp_path / "someone else")
    async with http_client(someone_else) as http:
        client = CoordinatorClient(running.url, "d-000000000001", "ab" * 32, http)
        with pytest.raises(CoordinatorGone, match="another computer answered"):
            await client.call("POST", "/register", LAPTOP, Settings)

    code = running.coordinator.pairing.new()
    with pytest.raises(CoordinatorGone, match="another computer answered"):
        await pair(running.url, code, "laptop", PairingStore(tmp_path / "w"), someone_else)
    assert running.coordinator.pairing.active  # the code never left the worker


async def test_plain_http_gets_no_answer(running: Running) -> None:
    async with httpx.AsyncClient(trust_env=False) as http:
        with pytest.raises(httpx.TransportError):
            await http.get(running.url.replace("https://", "http://") + "/devices")


async def test_both_screens_show_the_same_fingerprint(
    running: Running, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines: list[str] = []
    monkeypatch.setattr(commands, "worker_folder", lambda: tmp_path / "w")
    found = commands.Found("", "", running.url)

    pairing, _ = await commands._pair(
        found, "laptop", PairingStore(tmp_path / "w"), lines.append, running.coordinator.pairing.new
    )

    assert f"Its fingerprint: {fingerprint(running.certificate)}" in lines
    assert len(fingerprint(running.certificate).split()) == 5
    assert pairing.certificate == await asyncio.to_thread(server_certificate, running.url)


def test_the_certificate_is_made_once_and_kept(tmp_path: Path) -> None:
    path, first = own_certificate(tmp_path)
    _, again = own_certificate(tmp_path)
    _, other = own_certificate(tmp_path / "other")

    assert first == again != other
    assert "PRIVATE KEY" in path.read_text(encoding="ascii")
    assert "PRIVATE KEY" not in first


def test_a_device_without_the_cryptography_package_is_told_what_to_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "cryptography", None)  # importing it now fails

    with pytest.raises(TlsError, match="python-cryptography"):
        own_certificate(tmp_path)


def test_a_pairing_from_before_encryption_has_to_be_made_again(tmp_path: Path) -> None:
    old = Pairing(
        coordinator_id="c-0123456789ab",
        coordinator_name="omen",
        url="http://192.168.1.5:47821",
        device_id="d-0123456789ab",
    )
    store = PairingStore(tmp_path, use_keyring=False)
    store.save(old, "ab" * 32)

    assert store.load() is None


@pytest.mark.parametrize(
    "typed", ["192.168.1.5:47821", "http://192.168.1.5:47821/", " https://192.168.1.5:47821"]
)
def test_every_way_to_type_the_address_is_encrypted(typed: str) -> None:
    assert coordinator_url(typed) == "https://192.168.1.5:47821"
