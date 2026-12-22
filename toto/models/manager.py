"""Download, list and delete the models named in `toto.toml`.

Ollama models stay in Ollama's own store and are managed through its API, so nothing is stored
twice. GGUF files live in TOTO's cache folder as `<sha256>/<file>`. A file is moved there only
after its hash was checked, so anything in the cache can be used without asking the internet.
"""

import hashlib
import json
import logging
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import httpx
from pydantic import BaseModel

from toto.config import GgufModel, OllamaModel, TotoConfig
from toto.models.client import CONNECT_TIMEOUT_S, OpenAICompatClient, server_message

logger = logging.getLogger(__name__)

BYTES_PER_GB = 1000**3  # decimal, like Ollama, Hugging Face and disk labels
PARTIAL_DIR = ".partial"
SHA256_NAME = re.compile(r"[0-9a-f]{64}")

# Called with a short status and, when known, how much is done (0 to 1).
Progress = Callable[[str, float | None], None]


class ModelManagerError(Exception):
    """Something went wrong with a model file. The message is written for the user."""


class ModelInfo(BaseModel):
    """One registry entry. `size_bytes` is None when the model isn't on this device."""

    name: str
    backend: str
    source: str
    size_bytes: int | None


class ModelFiles(Protocol):
    """Where GGUF files come from."""

    def size(self, entry: GgufModel) -> int: ...

    def download(self, entry: GgufModel, folder: Path) -> Path: ...


class HuggingFaceFiles:
    """Downloads from Hugging Face. The only internet access TOTO has."""

    def size(self, entry: GgufModel) -> int:
        hub = self._hub()
        url = hub.hf_hub_url(entry.repo, entry.file, revision=entry.revision)
        try:
            return hub.get_hf_file_metadata(url).size or 0
        except Exception as error:
            raise ModelManagerError(f"Can't find {entry.repo}/{entry.file}: {error}") from error

    def download(self, entry: GgufModel, folder: Path) -> Path:
        try:
            path = self._hub().hf_hub_download(
                entry.repo, entry.file, revision=entry.revision, local_dir=folder
            )
        except Exception as error:
            raise ModelManagerError(f"Can't download {entry.file}: {error}") from error
        return Path(path)

    @staticmethod
    def _hub() -> Any:
        # Read once, when the library is first imported, so it has to be set before that.
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        try:
            import huggingface_hub
        except ImportError as error:
            raise ModelManagerError(
                "This device can't download from Hugging Face (huggingface-hub isn't installed, "
                "as on Android). Use an Ollama model, or let `toto worker` take a model from the "
                "coordinator."
            ) from error

        return huggingface_hub


class ModelManager:
    """Manages the models in the registry, and only those."""

    def __init__(
        self,
        config: TotoConfig,
        *,
        files: ModelFiles | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config
        self._files = files or HuggingFaceFiles()
        self._http = httpx.Client(
            base_url=config.base_url,
            timeout=httpx.Timeout(60, connect=CONNECT_TIMEOUT_S),
            transport=transport,
            trust_env=False,
        )

    def list_models(self) -> list[ModelInfo]:
        """Describe every registry entry. Raises if an Ollama model is listed and Ollama is off."""
        needs_ollama = any(isinstance(e, OllamaModel) for e in self._config.models.values())
        ollama_sizes = self._ollama_sizes() if needs_ollama else {}
        models = []
        for name, entry in self._config.models.items():
            if isinstance(entry, OllamaModel):
                source, size = entry.model, ollama_sizes.get(_with_tag(entry.model))
            else:
                path = self._cached_path(entry)
                source, size = entry.file, path.stat().st_size if path.is_file() else None
            models.append(
                ModelInfo(name=name, backend=entry.backend, source=source, size_bytes=size)
            )
        return models

    def pull(self, name: str, on_progress: Progress = lambda status, done: None) -> list[str]:
        """Make sure a model is on this device. Returns the files deleted to make room for it."""
        entry = self._entry(name)
        if isinstance(entry, OllamaModel):
            self._ollama_pull(entry.model, on_progress)
            return []
        return self._gguf_pull(entry, on_progress)

    def delete(self, names: list[str]) -> int:
        """Delete these models and return the bytes freed. Only registry names are accepted."""
        # Keyed by source, so a model that two of the names share is deleted once.
        doomed = {_source_key(entry): entry for entry in map(self._entry, names)}
        for name, entry in self._config.models.items():
            if name not in names and _source_key(entry) in doomed:
                raise ModelManagerError(f"'{name}' uses the same model. Name both to delete it.")

        sizes = {
            _source_key(self._entry(model.name)): model.size_bytes for model in self.list_models()
        }
        freed = 0
        for key, entry in doomed.items():
            size = sizes[key]
            if size is None:
                continue  # not on this device
            if isinstance(entry, OllamaModel):
                self._ollama("DELETE", "/api/delete", json={"model": entry.model})
            else:
                shutil.rmtree(self._cached_path(entry).parent)
            freed += size
        return freed

    def prune_cache(self) -> list[str]:
        """Delete GGUF files the registry no longer uses, then the oldest until under the cap.

        Ollama models are never touched, because Ollama may hold models TOTO knows nothing about.
        """
        wanted = {e.sha256 for e in self._config.models.values() if isinstance(e, GgufModel)}
        removed = []
        for path in self._cached_files():
            if path.parent.name not in wanted:
                shutil.rmtree(path.parent)
                removed.append(path.name)
        shutil.rmtree(self._config.cache_dir / PARTIAL_DIR, ignore_errors=True)
        return removed + self._make_room(0)

    def cache_size_bytes(self) -> int:
        return sum(path.stat().st_size for path in self._cached_files())

    def gguf_path(self, name: str) -> Path:
        """Path of a downloaded GGUF file. Marks it as just used, so it is pruned last."""
        entry = self._entry(name)
        if not isinstance(entry, GgufModel):
            raise ModelManagerError(f"'{name}' is stored by Ollama, not in TOTO's cache.")
        path = self._cached_path(entry)
        if not path.is_file():
            raise ModelManagerError(f"'{name}' isn't downloaded. Run: toto models pull {name}")
        path.touch()
        return path

    def _entry(self, name: str) -> OllamaModel | GgufModel:
        try:
            return self._config.models[name]
        except KeyError:
            known = ", ".join(self._config.models) or "none yet"
            raise ModelManagerError(
                f"No model called '{name}' in toto.toml (models there: {known})."
            ) from None

    # GGUF files

    def _gguf_pull(self, entry: GgufModel, on_progress: Progress) -> list[str]:
        path = self._cached_path(entry)
        if path.is_file():
            path.touch()
            on_progress("already downloaded", 1)
            return []

        size = self._files.size(entry)
        if size > self._cap_bytes:
            raise ModelManagerError(
                f"{entry.file} is {size / BYTES_PER_GB:.1f} GB, more than cache_max_gb "
                f"({self._config.cache_max_gb:g} GB)."
            )
        partial = self._config.cache_dir / PARTIAL_DIR / entry.sha256
        partial.mkdir(parents=True, exist_ok=True)
        removed = self._make_room(size)
        if size > shutil.disk_usage(partial).free:
            raise ModelManagerError(f"Not enough free disk space for {entry.file}.")

        on_progress("downloading", None)
        downloaded = self._files.download(entry, partial)
        on_progress("checking the file", None)
        actual = _sha256(downloaded)
        if actual != entry.sha256:
            shutil.rmtree(partial)
            raise ModelManagerError(
                f"{entry.file} has the wrong sha256, so it was deleted. "
                f"Expected {entry.sha256}, got {actual}."
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        downloaded.replace(path)
        shutil.rmtree(partial)
        path.touch()
        on_progress("done", 1)
        return removed

    def _make_room(self, size: int) -> list[str]:
        """Delete the least recently used files until `size` more bytes fit under the cap."""
        used = self.cache_size_bytes()
        removed = []
        for path in self._cached_files():
            if used + size <= self._cap_bytes:
                break
            used -= path.stat().st_size
            shutil.rmtree(path.parent)
            removed.append(path.name)
            logger.info("Deleted %s from the model cache", path.name)
        return removed

    def _cached_path(self, entry: GgufModel) -> Path:
        return self._config.cache_dir / entry.sha256 / Path(entry.file).name

    def _cached_files(self) -> list[Path]:
        """Every finished download, least recently used first.

        Only folders named after a hash are TOTO's. Anything else in there belongs to the user.
        """
        files = [
            path
            for path in self._config.cache_dir.glob("*/*.gguf")
            if SHA256_NAME.fullmatch(path.parent.name)
        ]
        return sorted(files, key=lambda path: path.stat().st_mtime)

    @property
    def _cap_bytes(self) -> float:
        return self._config.cache_max_gb * BYTES_PER_GB

    # Ollama

    def _ollama_sizes(self) -> dict[str, int]:
        models = self._ollama("GET", "/api/tags").json()["models"]
        return {model["name"]: model["size"] for model in models}

    def _ollama_pull(self, model: str, on_progress: Progress) -> None:
        # No read timeout: Ollama goes quiet for minutes while it checks a big download.
        timeout = httpx.Timeout(None, connect=CONNECT_TIMEOUT_S)
        try:
            with self._http.stream(
                "POST", "/api/pull", json={"model": model}, timeout=timeout
            ) as response:
                if response.is_error:
                    response.read()
                    raise ModelManagerError(f"{model}: {server_message(response)}")
                for line in response.iter_lines():
                    if line:
                        self._report_ollama_progress(model, json.loads(line), on_progress)
        except httpx.HTTPError as error:
            raise self._unreachable() from error

    @staticmethod
    def _report_ollama_progress(model: str, update: dict[str, Any], on_progress: Progress) -> None:
        # A failed pull still answers HTTP 200 and reports the error in the stream.
        if "error" in update:
            raise ModelManagerError(f"{model}: {update['error']}")
        total = update.get("total")
        done = update.get("completed", 0) / total if total else None
        on_progress(update.get("status", ""), done)

    def _ollama(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise self._unreachable() from error
        if response.is_error:
            raise ModelManagerError(server_message(response))
        return response

    def _unreachable(self) -> ModelManagerError:
        return ModelManagerError(f"Can't reach Ollama at {self._config.base_url}. Is it running?")


def make_client(config: TotoConfig, name: str) -> OpenAICompatClient:
    """Build the client for a model in the registry."""
    entry = config.models.get(name)
    if entry is None:
        raise ModelManagerError(f"No model called '{name}' in toto.toml.")
    if isinstance(entry, OllamaModel):
        return OpenAICompatClient(
            config.base_url, entry.model, context=entry.context, thinking=entry.thinking
        )
    # llama-server gets its context size when it starts, so there is nothing to set per request.
    return OpenAICompatClient(config.base_url, Path(entry.file).stem, thinking=entry.thinking)


def _source_key(entry: OllamaModel | GgufModel) -> str:
    return _with_tag(entry.model) if isinstance(entry, OllamaModel) else entry.sha256


def _with_tag(model: str) -> str:
    """Ollama stores `name` as `name:latest`."""
    return model if ":" in model.rpartition("/")[2] else f"{model}:latest"


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
