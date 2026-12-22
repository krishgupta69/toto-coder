"""Where pairings are kept, on both sides, and the signatures that rest on them."""

import os
from pathlib import Path

import pytest
from keyring.errors import NoKeyringError

from toto.net import pairing as pairing_module
from toto.net.auth import AuthError, NonceBook, check_request, read_claim, sign_request
from toto.net.pairing import DeviceStore, Pairing, PairingStore

PAIRING = Pairing(
    coordinator_id="c-0123456789ab",
    coordinator_name="omen",
    url="https://192.168.1.5:47821",
    device_id="d-0123456789ab",
    certificate="a certificate",
)
KEY = "ab" * 32


def test_the_key_goes_in_the_keyring_when_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(
        pairing_module.keyring, "set_password", lambda s, a, k: vault.__setitem__((s, a), k)
    )
    monkeypatch.setattr(pairing_module.keyring, "get_password", lambda s, a: vault.get((s, a)))
    store = PairingStore(tmp_path)

    store.save(PAIRING, KEY)

    assert store.load() == (PAIRING, KEY)
    assert not (tmp_path / "key.txt").exists()
    assert KEY not in (tmp_path / "pairing.json").read_text(encoding="utf-8")


def test_without_a_keyring_the_key_goes_in_a_private_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_keyring(*args: object) -> None:
        raise NoKeyringError("none here")

    monkeypatch.setattr(pairing_module.keyring, "set_password", no_keyring)
    monkeypatch.setattr(pairing_module.keyring, "get_password", no_keyring)
    store = PairingStore(tmp_path)

    store.save(PAIRING, KEY)

    assert store.load() == (PAIRING, KEY)
    assert (tmp_path / "key.txt").read_text(encoding="utf-8") == KEY
    store.forget()
    assert store.load() is None


def test_the_device_list_survives_a_restart_and_sees_removals(tmp_path: Path) -> None:
    path = tmp_path / "devices.json"
    store = DeviceStore(path, "omen")
    phone = store.add("phone")

    again = DeviceStore(path, "another name")
    other = DeviceStore(path, "omen")
    before = path.stat().st_mtime_ns
    other.remove("phone")
    os.utime(path, ns=(before, before))  # as if both saves fell in one clock tick, as on Windows

    assert again.coordinator_id == store.coordinator_id
    assert again.coordinator_name == "omen"
    assert store.get(phone.id) is None  # the first store reads the file again


def test_a_signature_covers_every_part_of_the_request() -> None:
    header, _ = sign_request(KEY, PAIRING.device_id, "POST", "/result", b'{"a": 1}', at=1000)
    claim = read_claim(header)

    check_request(KEY, claim, "POST", "/result", b'{"a": 1}')
    for method, path, body in (
        ("GET", "/result", b'{"a": 1}'),
        ("POST", "/lease", b'{"a": 1}'),
        ("POST", "/result", b'{"a": 2}'),
    ):
        with pytest.raises(AuthError):
            check_request(KEY, claim, method, path, body)


def test_nonces_and_times_stop_replays() -> None:
    nonces = NonceBook()
    header, _ = sign_request(KEY, PAIRING.device_id, "POST", "/lease", b"", at=1000)
    claim = read_claim(header)

    nonces.check(claim, now=1010)
    with pytest.raises(AuthError, match="already used"):
        nonces.check(claim, now=1020)
    with pytest.raises(AuthError, match="clock"):
        nonces.check(read_claim(sign_request(KEY, "d", "POST", "/", b"", at=1000)[0]), now=1100)


@pytest.mark.parametrize("header", [None, "", "Bearer abc", "Toto a:b:c", "Toto d:x:y:z"])
def test_malformed_headers_are_refused(header: str | None) -> None:
    with pytest.raises(AuthError):
        read_claim(header)
