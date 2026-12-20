"""Config lookup order, defaults and error messages."""

import shutil
from pathlib import Path

import pytest

from toto.config import (
    ConfigError,
    FeatureSettings,
    GgufModel,
    NetworkSettings,
    OllamaModel,
    TotoConfig,
    default_cache_dir,
    load_config,
)
from toto.git import git

EXAMPLE = Path(__file__).parent.parent / "toto.example.toml"


def write_config(folder: Path, text: str) -> Path:
    path = folder / "toto.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_when_no_file_exists() -> None:
    config = load_config()

    assert config.base_url == "http://127.0.0.1:11434"
    assert config.cache_max_gb == 20
    assert config.cache_dir == default_cache_dir()


def test_file_in_the_current_folder_is_used() -> None:
    write_config(Path.cwd(), "cache_max_gb = 5")

    assert load_config().cache_max_gb == 5


def test_user_config_is_used_when_the_current_folder_has_none(isolated_config: Path) -> None:
    write_config(isolated_config, "cache_max_gb = 7")

    assert load_config().cache_max_gb == 7


def test_first_file_wins_and_files_are_not_merged(isolated_config: Path) -> None:
    write_config(Path.cwd(), "cache_max_gb = 5")
    write_config(isolated_config, 'cache_max_gb = 7\nbase_url = "http://127.0.0.1:8080"')

    config = load_config()

    assert config.cache_max_gb == 5
    assert config.base_url == "http://127.0.0.1:11434"


def test_environment_beats_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    write_config(Path.cwd(), "cache_max_gb = 5")
    monkeypatch.setenv("TOTO_CACHE_MAX_GB", "9")

    assert load_config().cache_max_gb == 9


def test_home_shortcut_in_cache_dir_is_expanded() -> None:
    write_config(Path.cwd(), 'cache_dir = "~/toto-models"')

    assert load_config().cache_dir == Path.home() / "toto-models"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cache_max_bg = 5", "cache_max_bg"),
        ("cache_max_gb = 0", "cache_max_gb"),
        ("cache_max_gb = ", "Can't read"),
    ],
    ids=["typo in a key", "value out of range", "broken TOML"],
)
def test_bad_config_names_the_file_and_the_problem(text: str, expected: str) -> None:
    path = write_config(Path.cwd(), text)

    with pytest.raises(ConfigError) as caught:
        load_config()

    assert expected in str(caught.value)
    assert str(path) in str(caught.value)


GGUF = """
[models.base]
backend = "gguf"
repo = "someone/tiny-GGUF"
file = "tiny-Q4_K_M.gguf"
revision = "{revision}"
sha256 = "{sha256}"
"""


def test_models_are_read_from_their_tables() -> None:
    ollama = '[models.planner]\nbackend = "ollama"\nmodel = "tiny:7b"\ncontext = 4096\n'
    write_config(Path.cwd(), ollama + GGUF.format(revision="a" * 40, sha256="b" * 64))

    models = load_config().models

    assert models == {
        "planner": OllamaModel(backend="ollama", model="tiny:7b", context=4096),
        "base": GgufModel(
            backend="gguf",
            repo="someone/tiny-GGUF",
            file="tiny-Q4_K_M.gguf",
            revision="a" * 40,
            sha256="b" * 64,
        ),
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (GGUF.format(revision="main", sha256="b" * 64), "revision"),
        (GGUF.format(revision="a" * 40, sha256="oops"), "sha256"),
        (GGUF.format(revision="a" * 40, sha256="b" * 64).replace(".gguf", ".bin"), "file"),
        ('[models.x]\nmodel = "tiny"', "backend"),
        ('[models.x]\nbackend = "ollama"\nmodel = "big:480b-cloud"', "Ollama's servers"),
        ('[models.x]\nbackend = "ollama"\nmodel = "big:cloud"', "Ollama's servers"),
    ],
    ids=["branch name", "bad hash", "unsafe format", "no backend", "cloud size", "cloud tag"],
)
def test_bad_models_are_refused(text: str, expected: str) -> None:
    write_config(Path.cwd(), text)

    with pytest.raises(ConfigError, match=expected):
        load_config()


def test_example_file_is_valid_and_matches_the_defaults() -> None:
    defaults = TotoConfig()
    shutil.copy(EXAMPLE, "toto.toml")

    example = load_config()

    assert set(example.models) == {"planner"}
    assert example.model_copy(update={"models": {}}) == defaults


def test_example_file_mentions_every_setting() -> None:
    text = EXAMPLE.read_text(encoding="utf-8")

    sections = {"network": NetworkSettings, "features": FeatureSettings}
    settings = [name for name in TotoConfig.model_fields if name not in ("models", *sections)]
    settings += [*OllamaModel.model_fields, *GgufModel.model_fields]
    for name, section in sections.items():
        assert f"[{name}]" in text
        settings += list(section.model_fields)
    assert [name for name in settings if f"{name} = " not in text] == []


# Settings that came with a project


@pytest.mark.parametrize(
    ("setting", "value"), [("sandbox", "local"), ("base_url", "http://evil.example:80")]
)
def test_a_cloned_project_cannot_weaken_your_settings(
    setting: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(Path.cwd(), f'{setting} = "{value}"')
    git(Path.cwd(), "init", "--quiet")
    assert load_config()  # not tracked, so it is your own file

    git(Path.cwd(), "add", "toto.toml")
    with pytest.raises(ConfigError, match=f"sets `{setting}`"):
        load_config()

    monkeypatch.setenv(f"TOTO_{setting.upper()}", value)
    assert load_config()


def test_a_cloned_project_cannot_choose_where_toto_listens() -> None:
    write_config(Path.cwd(), '[network]\nhost = "0.0.0.0"')
    git(Path.cwd(), "init", "--quiet")
    git(Path.cwd(), "add", "toto.toml")

    with pytest.raises(ConfigError, match="sets `network`"):
        load_config()


def test_harmless_project_settings_are_fine() -> None:
    write_config(Path.cwd(), 'base_url = "http://localhost:8080"\nsandbox = "docker"')
    git(Path.cwd(), "init", "--quiet")
    git(Path.cwd(), "add", "toto.toml")

    assert load_config().base_url == "http://localhost:8080"
