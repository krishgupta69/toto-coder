"""TOTO's settings.

Values come from, in order: `TOTO_*` environment variables, the first `toto.toml` found
(current folder, then the user config folder), and finally the defaults below.
"""

import os
import sys
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

CONFIG_FILE_NAME = "toto.toml"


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


class TotoConfig(BaseSettings):
    """Every setting TOTO understands. Unknown keys are rejected so typos don't go unnoticed."""

    model_config = SettingsConfigDict(env_prefix="TOTO_", extra="forbid")

    base_url: str = "http://127.0.0.1:11434"
    cache_dir: Path = Field(default_factory=default_cache_dir)
    cache_max_gb: float = Field(default=20, gt=0)
    sandbox: Literal["docker", "local"] = "docker"
    models: dict[str, ModelEntry] = {}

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
    source = find_config_file() or "TOTO_* environment variables"
    try:
        return TotoConfig()
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in issue['loc'])}: {issue['msg']}"
            for issue in error.errors()
        )
        raise ConfigError(f"Invalid settings in {source}: {problems}") from error
    except (OSError, ValueError) as error:  # unreadable file, broken TOML or wrong encoding
        raise ConfigError(f"Can't read {source}: {error}") from error


def _env_path(name: str, fallback: Path) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else fallback
