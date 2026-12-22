"""Pairing: a new device joins once with a code from the coordinator's screen and gets its own key.

The coordinator's side is `PairingCode` (the 6-digit code) and `DeviceStore` (the paired devices).
The worker's side is `PairingStore`, which keeps the key in the OS keyring when there is one.
"""

import contextlib
import json
import logging
import os
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import keyring
from keyring.errors import KeyringError
from pydantic import BaseModel, Field

from toto.net.auth import new_key
from toto.net.protocol import ID, NAME

logger = logging.getLogger(__name__)

CODE_LIFETIME_S = 300
MAX_WRONG_TRIES = 5
KEYRING_SERVICE = "toto-coder"


class PairingError(Exception):
    """Pairing was refused. `status` is the HTTP status the coordinator answers with."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class PairingCode:
    """One code at a time. It works once, for 5 minutes, and stops after 5 wrong guesses.

    A new code only comes when the person at the coordinator asks for one, so guessing gets at
    most 5 tries out of a million each time they do.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._code: str | None = None
        self._made = 0.0
        self._wrong = 0

    def new(self) -> str:
        self._code = f"{secrets.randbelow(10**6):06d}"
        self._made = self._clock()
        self._wrong = 0
        return self._code

    def use(self, guess: str) -> None:
        """Accept the code once, or raise PairingError."""
        if self._code is None:
            raise PairingError("No pairing code is active. Ask for one on the coordinator.", 403)
        if self._clock() - self._made > CODE_LIFETIME_S:
            self._code = None
            raise PairingError("The pairing code has expired. Ask for a new one.", 410)
        if not secrets.compare_digest(guess.encode(), self._code.encode()):
            self._wrong += 1
            if self._wrong >= MAX_WRONG_TRIES:
                self._code = None
                logger.warning("Too many wrong pairing codes, so the code was cancelled.")
                raise PairingError("Too many wrong codes. Ask for a new one.", 423)
            raise PairingError("Wrong pairing code.", 401)
        self._code = None

    @property
    def active(self) -> bool:
        return self._code is not None and self._clock() - self._made <= CODE_LIFETIME_S


class PairedDevice(BaseModel):
    id: str = Field(pattern=ID)
    name: str = Field(pattern=NAME)
    key: str
    paired: str


class _DeviceFile(BaseModel):
    coordinator_id: str = Field(pattern=ID)
    coordinator_name: str = Field(pattern=NAME)
    devices: dict[str, PairedDevice] = {}


class DeviceStore:
    """The coordinator's paired devices, in a file only this user can read.

    The coordinator needs each device's key to check its signatures, so the keys are stored here.
    The file is read again when it changes, so `toto devices remove` works on a running coordinator.
    """

    def __init__(self, path: Path, name: str) -> None:
        self.path = path
        if path.exists():
            self._data = _DeviceFile.model_validate_json(path.read_text(encoding="utf-8"))
        else:
            self._data = _DeviceFile(coordinator_id=new_id("c"), coordinator_name=name)
            self._save()
        self._seen = _fingerprint(path)

    @property
    def coordinator_id(self) -> str:
        return self._data.coordinator_id

    @property
    def coordinator_name(self) -> str:
        return self._data.coordinator_name

    def add(self, name: str) -> PairedDevice:
        self._reload()
        device = PairedDevice(
            id=new_id("d"), name=name, key=new_key(), paired=f"{datetime.now(UTC):%Y-%m-%d %H:%M}"
        )
        self._data.devices[device.id] = device
        self._save()
        return device

    def get(self, device_id: str) -> PairedDevice | None:
        self._reload()
        return self._data.devices.get(device_id)

    def all(self) -> list[PairedDevice]:
        self._reload()
        return list(self._data.devices.values())

    def remove(self, id_or_name: str) -> list[PairedDevice]:
        """Forget a device by id or name. It can't connect again without pairing."""
        self._reload()
        gone = [d for d in self._data.devices.values() if id_or_name in (d.id, d.name)]
        for device in gone:
            del self._data.devices[device.id]
        if gone:
            self._save()
        return gone

    def _reload(self) -> None:
        now = _fingerprint(self.path)
        if now is not None and now != self._seen:
            self._data = _DeviceFile.model_validate_json(self.path.read_text(encoding="utf-8"))
            self._seen = now

    def _save(self) -> None:
        write_private(self.path, self._data.model_dump_json(indent=1))
        self._seen = _fingerprint(self.path)


def _fingerprint(path: Path) -> tuple[int, int, int] | None:
    """Changes whenever the file is saved again. The time alone isn't enough: on Windows two saves
    in the same clock tick (about 16 ms) get the same time. Every save replaces the file, which
    gives it a new file id.
    """
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


class Pairing(BaseModel):
    """What a worker remembers about the coordinator it paired with. The key is kept apart."""

    coordinator_id: str = Field(pattern=ID)
    coordinator_name: str = Field(pattern=NAME)
    url: str
    device_id: str = Field(pattern=ID)
    certificate: str = ""  # PEM: the only one this worker accepts (see `tls.py`)


class PairingStore:
    """A worker's pairing: details in a file, the key in the OS keyring or a user-only file."""

    def __init__(self, folder: Path, use_keyring: bool = True) -> None:
        self.folder = folder
        self._use_keyring = use_keyring

    def save(self, pairing: Pairing, key: str) -> None:
        if not self._keyring_set(_account(pairing), key):
            write_private(self.folder / "key.txt", key)
        write_private(self.folder / "pairing.json", pairing.model_dump_json(indent=1))

    def load(self) -> tuple[Pairing, str] | None:
        details = self.folder / "pairing.json"
        if not details.exists():
            return None
        pairing = Pairing.model_validate_json(details.read_text(encoding="utf-8"))
        if not pairing.certificate:
            return None  # paired before connections were encrypted: pair again
        key = self._keyring_get(_account(pairing))
        key_file = self.folder / "key.txt"
        if key is None and key_file.exists():
            key = key_file.read_text(encoding="utf-8").strip()
        return (pairing, key) if key else None

    def update_url(self, url: str) -> None:
        loaded = self.load()
        if loaded and loaded[0].url != url:
            pairing = loaded[0].model_copy(update={"url": url})
            write_private(self.folder / "pairing.json", pairing.model_dump_json(indent=1))

    def forget(self) -> None:
        loaded = self.load()
        if loaded:
            self._keyring_delete(_account(loaded[0]))
        for name in ("pairing.json", "key.txt"):
            (self.folder / name).unlink(missing_ok=True)

    def _keyring_set(self, account: str, key: str) -> bool:
        if not self._use_keyring:
            return False
        try:
            keyring.set_password(KEYRING_SERVICE, account, key)
        except (KeyringError, RuntimeError) as error:
            logger.info("No OS keyring (%s), so the key goes in a file only you can read.", error)
            return False
        return True

    def _keyring_get(self, account: str) -> str | None:
        if not self._use_keyring:
            return None
        try:
            return keyring.get_password(KEYRING_SERVICE, account)
        except (KeyringError, RuntimeError):
            return None

    def _keyring_delete(self, account: str) -> None:
        if not self._use_keyring:
            return
        with contextlib.suppress(KeyringError, RuntimeError):
            keyring.delete_password(KEYRING_SERVICE, account)


def _account(pairing: Pairing) -> str:
    return f"{pairing.coordinator_id}/{pairing.device_id}"


def new_id(kind: str) -> str:
    return f"{kind}-{secrets.token_hex(6)}"


def write_private(path: Path, text: str) -> None:
    """Write a file only this user can read. On Windows, files in the user's profile already are."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.unlink(missing_ok=True)
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(text)
    temp.replace(path)


def read_json(path: Path) -> dict[str, object] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
