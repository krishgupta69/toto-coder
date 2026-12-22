"""TOTO's settings.

Values come from, in order: `TOTO_*` environment variables, the first `toto.toml` found
(current folder, then the user config folder), and finally the defaults below.
"""

import os
import sys
import tomllib
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from toto.git import GitError, git

CONFIG_FILE_NAME = "toto.toml"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class ConfigError(Exception):
    """The config can't be used. The message is written for the user."""


def user_config_dir() -> Path:
    """Per-user folder for `toto.toml`, following each OS's convention."""
    if sys.platform == "win32":
        return _env_path("APPDATA", Path.home() / "AppData" / "Roaming") / "toto"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "toto"
    return _env_path("XDG_CONFIG_HOME", Path.home() / ".config") / "toto"


def default_cache_dir() -> Path:
    """Per-user folder for downloaded models, following each OS's convention."""
    if sys.platform == "win32":
        return _env_path("LOCALAPPDATA", Path.home() / "AppData" / "Local") / "toto" / "models"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "toto" / "models"
    return _env_path("XDG_CACHE_HOME", Path.home() / ".cache") / "toto" / "models"


def find_config_file() -> Path | None:
    """Return the first `toto.toml` that exists. Files are not merged."""
    candidates = (Path.cwd() / CONFIG_FILE_NAME, user_config_dir() / CONFIG_FILE_NAME)
    return next((path for path in candidates if path.is_file()), None)


class ModelSettings(BaseModel):
    """Settings every model has."""

    model_config = ConfigDict(extra="forbid")

    context: int = Field(default=8192, ge=1024)
    thinking: bool = False


class OllamaModel(ModelSettings):
    """A model that Ollama downloads, stores and runs."""

    backend: Literal["ollama"]
    model: str = Field(min_length=1)

    @field_validator("model")
    @classmethod
    def _must_run_locally(cls, value: str) -> str:
        if value.rpartition(":")[2].endswith("cloud"):
            raise ValueError("this model runs on Ollama's servers, and TOTO only uses local models")
        return value


class GgufModel(ModelSettings):
    """A model file TOTO downloads from Hugging Face, for llama-server."""

    backend: Literal["gguf"]
    repo: str = Field(pattern=r"^[\w.-]+/[\w.-]+$")
    file: str = Field(pattern=r"\.gguf$")
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


ModelEntry = Annotated[OllamaModel | GgufModel, Field(discriminator="backend")]


class NetworkSettings(BaseModel):
    """How this device works with others on the same Wi-Fi (`toto serve`, `toto worker`)."""

    model_config = ConfigDict(extra="forbid")

    port: int = Field(default=47821, ge=1024, le=65535)
    # Empty: this computer's address on the local network. Never 0.0.0.0 unless you set it.
    host: str = ""
    # How other devices see this one. Empty: the computer's own name.
    name: str = Field(default="", pattern=r"^[\w .-]{0,40}$")
    # What this device does for a coordinator. A test runner needs a sandbox.
    roles: list[Literal["coder", "test-runner"]] = ["coder", "test-runner"]
    specialists: list[str] = []  # empty: any
    slots: int = Field(default=1, ge=1, le=8)  # jobs a worker writes at the same time
    lease_timeout_s: float = Field(default=180, ge=1)
    heartbeat_s: float = Field(default=10, gt=0)


class FeatureSettings(BaseModel):
    """Parts of TOTO that are off until the benchmark shows they help: docs/RESULTS_FEATURES.md."""

    model_config = ConfigDict(extra="forbid")

    specialists: bool = False  # give each job its specialist's profile from toto/specialists/
    review: bool = False  # the PR agent reviews each job's change and the whole change
    mistakes: bool = False  # warn jobs about similar mistakes made before in the project


class TotoConfig(BaseSettings):
    """Every setting TOTO understands. Unknown keys are rejected so typos don't go unnoticed."""

    model_config = SettingsConfigDict(env_prefix="TOTO_", extra="forbid")

    base_url: str = "http://127.0.0.1:11434"
    cache_dir: Path = Field(default_factory=default_cache_dir)
    cache_max_gb: float = Field(default=20, gt=0)
    sandbox: Literal["docker", "local"] = "docker"
    models: dict[str, ModelEntry] = {}
    network: NetworkSettings = NetworkSettings()
    features: FeatureSettings = FeatureSettings()

    @field_validator("cache_dir")
    @classmethod
    def _expand_home(cls, value: Path) -> Path:
        return value.expanduser()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        toml = TomlConfigSettingsSource(settings_cls, find_config_file())
        return init_settings, env_settings, toml


def load_config() -> TotoConfig:
    """Load the settings, turning any problem into one readable `ConfigError`."""
    file = find_config_file()
    source = file or "TOTO_* environment variables"
    try:
        config = TotoConfig()
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in issue['loc'])}: {issue['msg']}"
            for issue in error.errors()
        )
        raise ConfigError(f"Invalid settings in {source}: {problems}") from error
    except (OSError, ValueError) as error:  # unreadable file, broken TOML or wrong encoding
        raise ConfigError(f"Can't read {source}: {error}") from error
    if file and file.parent == Path.cwd():
        _refuse_risky_project_settings(file, config)
    return config


def _refuse_risky_project_settings(file: Path, config: TotoConfig) -> None:
    """Don't let a project you cloned switch off the sandbox or send your prompts elsewhere.

    A `toto.toml` that git tracks came with the project, so someone else may have written it.
    """
    remote_server = (urlsplit(config.base_url).hostname or "") not in LOOPBACK_HOSTS
    risky = {
        "sandbox": config.sandbox == "local",
        "base_url": remote_server,
        "network": bool(config.network.host),  # it could make TOTO listen on every network
    }
    in_file = tomllib.loads(file.read_text(encoding="utf-8"))
    chosen = [
        name
        for name, is_risky in risky.items()
        # An environment variable is your own choice and beats the file.
        if is_risky and name in in_file and f"TOTO_{name.upper()}" not in os.environ
    ]
    if not chosen:
        return
    try:
        git(file.parent, "ls-files", "--error-unmatch", file.name)
    except GitError:
        return  # your own file: git doesn't know it, or this isn't a git repo
    raise ConfigError(
        f"{file} is part of this project and sets `{chosen[0]}`, which could expose your computer "
        f"or your code. If you trust it, set TOTO_{chosen[0].upper()} yourself or move the "
        f"setting to {user_config_dir() / CONFIG_FILE_NAME}."
    )


def _env_path(name: str, fallback: Path) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else fallback
