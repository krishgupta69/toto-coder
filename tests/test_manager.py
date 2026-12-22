"""The model manager with a fake Ollama and fake downloads."""

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from toto.config import GgufModel, OllamaModel, TotoConfig
from toto.models.manager import (
    BYTES_PER_GB,
    HuggingFaceFiles,
    ModelManager,
    ModelManagerError,
    make_client,
)

MB = 1000**2
CONTENT = {name: name.encode() * MB for name in ("a", "b", "c")}  # 1 MB each


def gguf(name: str, **changes: Any) -> GgufModel:
    fields = {
        "backend": "gguf",
        "repo": "someone/models",
        "file": f"{name}.gguf",
        "revision": "0" * 40,
        "sha256": hashlib.sha256(CONTENT[name]).hexdigest(),
    }
    return GgufModel.model_validate(fields | changes)


def ollama(model: str) -> OllamaModel:
    return OllamaModel(backend="ollama", model=model)


class FakeFiles:
    """Stands in for Hugging Face."""

    def __init__(self) -> None:
        self.downloads: list[str] = []

    def size(self, entry: GgufModel) -> int:
        return len(CONTENT[Path(entry.file).stem])

    def download(self, entry: GgufModel, folder: Path) -> Path:
        self.downloads.append(entry.file)
        path = folder / entry.file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(CONTENT[path.stem])
        return path


class FakeOllama:
    """The three Ollama endpoints the manager uses."""

    def __init__(self, models: dict[str, int], pull_stream: list[dict[str, Any]] | None = None):
        self.models = models
        self.pull_stream = pull_stream or [{"status": "success"}]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            models = [{"name": name, "size": size} for name, size in self.models.items()]
            return httpx.Response(200, json={"models": models})
        model = json.loads(request.content)["model"]
        if request.url.path == "/api/pull":
            return httpx.Response(200, text="\n".join(json.dumps(x) for x in self.pull_stream))
        assert (request.method, request.url.path) == ("DELETE", "/api/delete")
        del self.models[model if ":" in model else f"{model}:latest"]
        return httpx.Response(200)


def no_network(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("offline")


def make_manager(
    tmp_path: Path, models: dict[str, Any], *, server: Any = no_network, cap_mb: float = 100
) -> tuple[ModelManager, FakeFiles]:
    config = TotoConfig(
        cache_dir=tmp_path / "cache", cache_max_gb=cap_mb * MB / BYTES_PER_GB, models=models
    )
    files = FakeFiles()
    return ModelManager(config, files=files, transport=httpx.MockTransport(server)), files


def set_last_used(manager: ModelManager, name: str, when: int) -> None:
    os.utime(manager.gguf_path(name), (when, when))


# GGUF downloads


def test_pull_downloads_checks_and_lists_a_gguf_file(tmp_path: Path) -> None:
    manager, _ = make_manager(tmp_path, {"a": gguf("a"), "b": gguf("b")})

    assert manager.pull("a") == []

    assert manager.gguf_path("a").read_bytes() == CONTENT["a"]
    assert [model.size_bytes for model in manager.list_models()] == [MB, None]
    assert manager.cache_size_bytes() == MB


def test_a_cached_file_works_offline(tmp_path: Path) -> None:
    manager, files = make_manager(tmp_path, {"a": gguf("a")})
    manager.pull("a")

    manager.pull("a")

    assert files.downloads == ["a.gguf"]


def test_a_file_in_a_repo_subfolder_works(tmp_path: Path) -> None:
    manager, _ = make_manager(tmp_path, {"a": gguf("a", file="Q4/a.gguf")})

    manager.pull("a")

    assert manager.gguf_path("a").name == "a.gguf"


def test_a_wrong_hash_is_refused_and_deleted(tmp_path: Path) -> None:
    manager, _ = make_manager(tmp_path, {"a": gguf("a", sha256="f" * 64)})

    with pytest.raises(ModelManagerError, match="wrong sha256"):
        manager.pull("a")

    assert list(tmp_path.rglob("*.gguf")) == []


def test_pull_deletes_the_least_recently_used_file_to_stay_under_the_cap(tmp_path: Path) -> None:
    models = {name: gguf(name) for name in "abc"}
    manager, _ = make_manager(tmp_path, models, cap_mb=2)
    manager.pull("a")
    manager.pull("b")
    set_last_used(manager, "a", 2000)  # older download, but used more recently
    set_last_used(manager, "b", 1000)

    assert manager.pull("c") == ["b.gguf"]

    assert [model.size_bytes for model in manager.list_models()] == [MB, None, MB]


def test_a_model_bigger_than_the_cap_is_refused_before_anything_is_deleted(tmp_path: Path) -> None:
    make_manager(tmp_path, {"a": gguf("a")})[0].pull("a")
    manager, files = make_manager(tmp_path, {"a": gguf("a"), "b": gguf("b")}, cap_mb=0.5)

    with pytest.raises(ModelManagerError, match="more than cache_max_gb"):
        manager.pull("b")

    assert files.downloads == []
    assert manager.gguf_path("a").is_file()


def test_prune_cache_removes_files_the_registry_dropped(tmp_path: Path) -> None:
    both, _ = make_manager(tmp_path, {"a": gguf("a"), "b": gguf("b")})
    both.pull("a")
    both.pull("b")
    only_a, _ = make_manager(tmp_path, {"a": gguf("a")})

    assert only_a.prune_cache() == ["b.gguf"]

    assert only_a.gguf_path("a").is_file()


def test_prune_cache_removes_the_oldest_files_after_the_cap_is_lowered(tmp_path: Path) -> None:
    models = {name: gguf(name) for name in "abc"}
    manager, _ = make_manager(tmp_path, models)
    for when, name in enumerate("cab", start=1000):
        manager.pull(name)
        set_last_used(manager, name, when)

    assert make_manager(tmp_path, models, cap_mb=1)[0].prune_cache() == ["c.gguf", "a.gguf"]


def test_prune_never_touches_folders_toto_did_not_make(tmp_path: Path) -> None:
    mine = tmp_path / "cache" / "my-models" / "precious.gguf"
    mine.parent.mkdir(parents=True)
    mine.write_bytes(b"x" * MB)
    manager, _ = make_manager(tmp_path, {}, cap_mb=0.1)

    assert manager.prune_cache() == []
    assert mine.is_file()


def test_gguf_path_says_how_to_get_a_missing_model(tmp_path: Path) -> None:
    manager, _ = make_manager(tmp_path, {"a": gguf("a")})

    with pytest.raises(ModelManagerError, match="toto models pull a"):
        manager.gguf_path("a")


# Ollama


def test_list_shows_ollama_sizes_and_fills_in_the_latest_tag(tmp_path: Path) -> None:
    server = FakeOllama({"tiny:latest": 5 * MB, "other:3b": 9 * MB})
    models = {"one": ollama("tiny"), "two": ollama("missing:1b")}
    manager, _ = make_manager(tmp_path, models, server=server)

    assert [model.size_bytes for model in manager.list_models()] == [5 * MB, None]


def test_ollama_pull_reports_progress_and_keeps_no_second_copy(tmp_path: Path) -> None:
    stream = [
        {"status": "pulling", "total": 200, "completed": 50},
        {"status": "verifying"},
        {"status": "success"},
    ]
    manager, files = make_manager(
        tmp_path, {"one": ollama("tiny")}, server=FakeOllama({}, pull_stream=stream)
    )
    seen: list[tuple[str, float | None]] = []

    manager.pull("one", lambda status, done: seen.append((status, done)))

    assert seen == [("pulling", 0.25), ("verifying", None), ("success", None)]
    assert files.downloads == []
    assert manager.cache_size_bytes() == 0


def test_ollama_pull_error_inside_the_stream_is_raised(tmp_path: Path) -> None:
    stream = [{"status": "pulling manifest"}, {"error": "file does not exist"}]
    manager, _ = make_manager(
        tmp_path, {"one": ollama("nope:1b")}, server=FakeOllama({}, pull_stream=stream)
    )

    with pytest.raises(ModelManagerError, match="nope:1b: file does not exist"):
        manager.pull("one")


def test_delete_removes_only_the_named_models(tmp_path: Path) -> None:
    server = FakeOllama({"tiny:latest": 5 * MB, "big:7b": 7 * MB, "not-in-registry:1b": MB})
    models = {"one": ollama("tiny"), "two": ollama("big:7b"), "a": gguf("a")}
    manager, _ = make_manager(tmp_path, models, server=server)
    manager.pull("a")

    assert manager.delete(["one", "a"]) == 6 * MB

    assert server.models == {"big:7b": 7 * MB, "not-in-registry:1b": MB}
    assert manager.cache_size_bytes() == 0


def test_delete_ignores_models_that_are_not_downloaded(tmp_path: Path) -> None:
    server = FakeOllama({"big:7b": 7 * MB})
    manager, _ = make_manager(tmp_path, {"one": ollama("tiny")}, server=server)

    assert manager.delete(["one"]) == 0


def test_delete_refuses_a_model_another_entry_still_uses(tmp_path: Path) -> None:
    server = FakeOllama({"tiny:latest": 5 * MB})
    models = {"planner": ollama("tiny"), "worker": ollama("tiny:latest")}
    manager, _ = make_manager(tmp_path, models, server=server)

    with pytest.raises(ModelManagerError, match="'planner' uses the same model"):
        manager.delete(["worker"])
    assert manager.delete(["worker", "planner"]) == 5 * MB
    assert server.models == {}


def test_ollama_being_off_is_readable(tmp_path: Path) -> None:
    manager, _ = make_manager(tmp_path, {"one": ollama("tiny")})

    for action in (manager.list_models, lambda: manager.pull("one")):
        with pytest.raises(ModelManagerError, match="Can't reach Ollama"):
            action()


def test_unknown_names_list_the_known_ones(tmp_path: Path) -> None:
    manager, _ = make_manager(tmp_path, {"one": ollama("tiny")})

    for action in (manager.pull, lambda name: manager.delete([name]), manager.gguf_path):
        with pytest.raises(ModelManagerError, match=r"'nope'.*models there: one"):
            action("nope")


# Clients


def test_make_client_sets_the_context_only_for_ollama() -> None:
    entry = OllamaModel(backend="ollama", model="tiny", context=4096, thinking=True)
    config = TotoConfig(models={"one": entry, "a": gguf("a")})

    one, a = make_client(config, "one"), make_client(config, "a")

    assert (one.model, one.context, one.thinking) == ("tiny", 4096, True)
    assert (a.model, a.context, a.thinking) == ("a", None, False)


def test_without_the_hugging_face_library_the_error_says_what_to_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)  # importing it now fails

    with pytest.raises(ModelManagerError, match="let `toto worker` take a model"):
        HuggingFaceFiles().download(gguf("a"), tmp_path)
