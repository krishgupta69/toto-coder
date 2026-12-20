"""Shared fixtures."""

import subprocess
from pathlib import Path
from typing import Any

import pytest
from keyring.errors import NoKeyringError

from toto import config
from toto import devices as devices_module
from toto import run as run_module
from toto.graph import Check
from toto.net import pairing
from toto.sandbox import CheckResult

OK = CheckResult(passed=True, exit_code=0, output="", seconds=0.1)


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


# Whole runs with scripted models (test_run.py, test_features.py)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "app.py").write_bytes(b"x = 1\n")
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "start"]):
        subprocess.run(["git", "-C", str(folder), *identity, *args], check=True)
    return folder


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch) -> list[CheckResult]:
    """Results for the next checks, in order. Every check after those passes."""
    results: list[CheckResult] = []
    seen: list[Check] = []

    async def fake_check(check: Check, *args: Any) -> CheckResult:
        seen.append(check)
        return results.pop(0) if results else OK

    monkeypatch.setattr(devices_module, "run_check", fake_check)
    monkeypatch.setattr(run_module, "ensure_ready", lambda mode: None)
    return results
