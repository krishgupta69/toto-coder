"""Shared fixtures."""

from pathlib import Path

import pytest
from keyring.errors import NoKeyringError

from toto import config
from toto.net import pairing


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep this computer's own settings out of every test. Returns the fake user config dir."""
    for name in config.TotoConfig.model_fields:
        monkeypatch.delenv(f"TOTO_{name.upper()}", raising=False)
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    user_dir = tmp_path / "user-config"
    user_dir.mkdir()
    monkeypatch.setattr(config, "user_config_dir", lambda: user_dir)
    return user_dir


@pytest.fixture(autouse=True)
def no_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read or write this computer's real keyring. Tests that need one fake it."""

    def missing(*args: object) -> None:
        raise NoKeyringError("tests don't use the real keyring")

    for name in ("set_password", "get_password", "delete_password"):
        monkeypatch.setattr(pairing.keyring, name, missing)
