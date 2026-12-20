"""Config lookup order, defaults and error messages."""

import shutil
from pathlib import Path

import pytest

from toto.config import ConfigError, TotoConfig, default_cache_dir, load_config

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


def test_example_file_is_valid_and_matches_the_defaults() -> None:
    defaults = TotoConfig()
    shutil.copy(EXAMPLE, "toto.toml")

    assert load_config() == defaults


def test_example_file_mentions_every_setting() -> None:
    text = EXAMPLE.read_text(encoding="utf-8")

    assert [name for name in TotoConfig.model_fields if f"{name} = " not in text] == []
