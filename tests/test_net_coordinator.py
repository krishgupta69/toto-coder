"""The coordinator's HTTP API as a stranger on the Wi-Fi sees it: what gets in and what doesn't."""

import base64
import io
import tarfile
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from toto.config import TotoConfig
from toto.net import coordinator as coordinator_module
from toto.net.auth import SIGNATURE_HEADER, TIME_HEADER, AuthError, check_reply, sign_request
from toto.net.coordinator import (
    MAX_SMALL_BODY,
    NetworkError,
    Running,
    bind_address,
    create_app,
    serving,
)
from toto.net.pairing import CODE_LIFETIME_S, MAX_WRONG_TRIES, PairingCode, PairingStore
from toto.net.protocol import Registration
from toto.net.worker_daemon import (
    CoordinatorClient,
    Unpaired,
    http_client,
    pair,
    unpack_archive,
)
from toto.sandbox import SandboxError

REGISTRATION = Registration(
    name="laptop", os="test", cpu_cores=1, ram_gb=8, gpus=[], roles=["coder"], toto_version="t"
).model_dump_json()


@pytest.fixture
async def running(tmp_path: Path) -> AsyncIterator[Running]:
    config = TotoConfig(cache_dir=tmp_path / "models")
    async with serving(
        config, host="127.0.0.1", port=0, folder=tmp_path / "coordinator", announce=False
    ) as up:
        yield up


@pytest.fixture
async def http(running: Running) -> AsyncIterator[httpx.AsyncClient]:
    async with http_client(running.certificate) as client:
        yield client


async def paired(running: Running, tmp_path: Path) -> tuple[str, str]:
    code = running.coordinator.pairing.new()
    store = PairingStore(tmp_path / "w", use_keyring=False)
    pairing, key = await pair(running.url, code, "laptop", store, running.certificate)
    return pairing.device_id, key


async def signed_post(
    http: httpx.AsyncClient,
    url: str,
    device: str,
    key: str,
    path: str,
    body: str,
    at: int | None = None,
) -> tuple[httpx.Response, str]:
    header, signature = sign_request(key, device, "POST", path, body.encode(), at)
    response = await http.post(url + path, content=body, headers={"Authorization": header})
    return response, signature


async def test_requests_without_a_valid_signature_get_401(
    running: Running, http: httpx.AsyncClient, tmp_path: Path
) -> None:
    device, key = await paired(running, tmp_path)
    url = running.url

    unsigned = await http.post(url + "/register", content=REGISTRATION)
    bearer = await http.post(
        url + "/register", content=REGISTRATION, headers={"Authorization": f"Bearer {key}"}
    )
    wrong_key, _ = await signed_post(http, url, device, "ab" * 32, "/register", REGISTRATION)
    stranger, _ = await signed_post(http, url, "d-000000000000", key, "/register", REGISTRATION)
    stale, _ = await signed_post(http, url, device, key, "/register", REGISTRATION, at=1)

    assert [r.status_code for r in (unsigned, bearer, wrong_key, stranger, stale)] == [401] * 5
    assert "isn't paired" in stranger.json()["detail"]
    assert "clock" in stale.json()["detail"]

    good, signature = await signed_post(http, url, device, key, "/register", REGISTRATION)
    assert good.status_code == 200
    check_reply(
        key,
        signature,
        200,
        good.headers[TIME_HEADER],
        good.content,
        good.headers[SIGNATURE_HEADER],
    )
    with pytest.raises(AuthError):  # a reply someone changed on the way
        check_reply(key, signature, 200, good.headers[TIME_HEADER], b"{}", "0" * 64)


async def test_a_recorded_request_cannot_be_sent_again(
    running: Running, http: httpx.AsyncClient, tmp_path: Path
) -> None:
    device, key = await paired(running, tmp_path)
    header, _ = sign_request(key, device, "POST", "/register", REGISTRATION.encode())
    headers = {"Authorization": header}

    first = await http.post(running.url + "/register", content=REGISTRATION, headers=headers)
    again = await http.post(running.url + "/register", content=REGISTRATION, headers=headers)
    changed = await http.post(
        running.url + "/register", content=REGISTRATION.replace("laptop", "evil"), headers=headers
    )

    assert first.status_code == 200
    assert again.status_code == changed.status_code == 401
    assert "already used" in again.json()["detail"]


async def test_the_pairing_code_works_once_and_stops_after_wrong_guesses(
    running: Running, http: httpx.AsyncClient
) -> None:
    async def try_code(code: str) -> int:
        body = {"code": code, "name": "phone"}
        return (await http.post(running.url + "/pair", json=body)).status_code

    assert await try_code("123456") == 403  # no code until someone asks for one
    code = running.coordinator.pairing.new()
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    assert [await try_code(wrong) for _ in range(MAX_WRONG_TRIES)] == [401] * 4 + [423]
    assert await try_code(code) == 403  # locked: the right code no longer works either

    code = running.coordinator.pairing.new()
    assert await try_code(code) == 200
    assert await try_code(code) == 403  # used up


def test_a_pairing_code_expires() -> None:
    now = [0.0]
    pairing = PairingCode(clock=lambda: now[0])
    code = pairing.new()

    now[0] = CODE_LIFETIME_S + 1

    with pytest.raises(Exception, match="expired"):
        pairing.use(code)


async def test_a_removed_device_is_shut_out(
    running: Running, http: httpx.AsyncClient, tmp_path: Path
) -> None:
    device, key = await paired(running, tmp_path)

    running.coordinator.store.remove("laptop")
    response, _ = await signed_post(http, running.url, device, key, "/register", REGISTRATION)

    assert response.status_code == 401


async def test_huge_bodies_are_refused_before_anything_reads_them(
    running: Running, http: httpx.AsyncClient
) -> None:
    big = "x" * (MAX_SMALL_BODY + 1)

    declared = await http.post(running.url + "/pair", content=big)

    async def chunks() -> AsyncIterator[bytes]:  # no Content-Length, so it must count
        for _ in range(100):
            yield b"x" * 1024

    streamed = await http.post(running.url + "/pair", content=chunks())

    assert declared.status_code == streamed.status_code == 413


async def test_the_model_endpoint_only_serves_models_named_in_the_config(tmp_path: Path) -> None:
    sha = "a" * 64
    entry = {
        "backend": "gguf",
        "repo": "someone/model",
        "file": "small.gguf",
        "revision": "b" * 40,
        "sha256": sha,
    }
    config = TotoConfig(cache_dir=tmp_path / "models", models={"worker": entry})
    (tmp_path / "models" / sha).mkdir(parents=True)
    (tmp_path / "models" / sha / "small.gguf").write_bytes(b"GGUF weights")
    (tmp_path / "secret.txt").write_text("private", encoding="utf-8")

    async with (
        serving(
            config, host="127.0.0.1", port=0, folder=tmp_path / "coordinator", announce=False
        ) as up,
        http_client(up.certificate) as http,
    ):
        device, key = await paired(up, tmp_path)

        async def get(path: str) -> httpx.Response:
            header, _ = sign_request(key, device, "GET", path, b"")
            return await http.get(up.url + path, headers={"Authorization": header})

        model = await get("/models/worker")
        sneaky = [
            await get(path)
            for path in (
                "/models/secret.txt",
                "/models/..%2Fsecret.txt",
                "/models/%2E%2E%2F%2E%2E%2Fsecret.txt",
            )
        ]
        offers = await get("/models")

    assert model.content == b"GGUF weights"
    assert all(response.status_code == 404 for response in sneaky)
    assert offers.json()[0]["sha256"] == sha and offers.json()[0]["available"]


def test_fastapi_telemetry_is_off_whatever_the_environment_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    app = create_app(coordinator_module.Coordinator(TotoConfig(), tmp_path))

    settings = app._telemetry  # type: ignore[attr-defined]

    assert not any(settings[key] for key in ("tracing", "metrics", "logs", "auto_configure"))


async def test_a_worker_refuses_replies_its_coordinator_did_not_sign() -> None:
    def fake_coordinator(request: httpx.Request) -> httpx.Response:
        lease = {"lease_id": "L-" + "0" * 16, "lease_timeout_s": 180, "job": {}}
        return httpx.Response(200, json=lease, headers={SIGNATURE_HEADER: "f" * 64})

    async with httpx.AsyncClient(transport=httpx.MockTransport(fake_coordinator)) as http:
        client = CoordinatorClient("https://192.168.1.9:47821", "d-000000000001", "ab" * 32, http)
        with pytest.raises(Unpaired, match="isn't signed by the coordinator"):
            await client.call("POST", "/lease", None, Registration)


def test_the_server_listens_only_on_a_private_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(coordinator_module, "lan_address", lambda: "192.168.1.20")
    assert bind_address(TotoConfig()) == "192.168.1.20"

    monkeypatch.setattr(coordinator_module, "lan_address", lambda: "8.8.8.8")
    with pytest.raises(NetworkError, match="private network"):
        bind_address(TotoConfig())

    assert bind_address(TotoConfig(network={"host": "8.8.8.8"})) == "8.8.8.8"


def archive_with(add: str) -> str:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        good = tarfile.TarInfo("app.py")
        good.size = 6
        tar.addfile(good, io.BytesIO(b"x = 1\n"))
        bad = tarfile.TarInfo(add if add != "link" else "sneaky")
        if add == "link":
            bad.type, bad.linkname = tarfile.SYMTYPE, "/etc/passwd"
        else:
            bad.size = 4
        tar.addfile(bad, io.BytesIO(b"evil") if add != "link" else None)
    return base64.b64encode(buffer.getvalue()).decode()


@pytest.mark.parametrize("bad", ["link", "../outside.py"])
def test_a_check_s_project_cannot_reach_outside_its_folder(bad: str, tmp_path: Path) -> None:
    with pytest.raises(SandboxError):
        unpack_archive(archive_with(bad), tmp_path / "check")

    assert not (tmp_path / "outside.py").exists()


@pytest.mark.parametrize("name", ["lib/util.py", "/lib/util.py"])
def test_a_project_unpacks_inside_its_folder(name: str, tmp_path: Path) -> None:
    unpack_archive(archive_with(name), tmp_path / "check")

    assert (tmp_path / "check" / "lib" / "util.py").read_bytes() == b"evil"


async def test_the_local_admin_key_can_only_list_devices(
    running: Running, http: httpx.AsyncClient
) -> None:
    key = running.coordinator.admin_key
    header, _ = sign_request(key, "admin", "GET", "/devices", b"")
    listed = await http.get(running.url + "/devices", headers={"Authorization": header})
    joined, _ = await signed_post(http, running.url, "admin", key, "/register", REGISTRATION)

    assert listed.status_code == 200
    assert joined.status_code == 403
