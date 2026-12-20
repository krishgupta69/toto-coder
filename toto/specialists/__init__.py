"""Specialist profiles: what each kind of job is told, how freely it may answer and which files fit.

Each profile is a Markdown file next to this one, `<name>.md`. It starts with TOML settings between
`+++` lines (Python reads TOML itself, so no extra library), then the text a worker is given: rules
and one short example. The planner may only pick these names.
"""

import tomllib
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import PurePosixPath

MARK = "+++"


class ProfileError(Exception):
    """A profile file is broken: a bug in TOTO itself, not something the user did."""


@dataclass(frozen=True)
class Profile:
    name: str
    extensions: tuple[str, ...]
    temperature: float
    prompt: str

    def fits(self, file: str) -> bool:
        return PurePosixPath(file).suffix.lower() in self.extensions


def parse_profile(name: str, text: str) -> Profile:
    """Read one profile: TOML settings between `+++` lines, then the prompt."""
    lines = text.replace("\r\n", "\n").split("\n")
    if lines[0] != MARK or MARK not in lines[1:]:
        raise ProfileError(f"{name}.md must start with settings between {MARK} lines.")
    end = lines.index(MARK, 1)
    try:
        settings = tomllib.loads("\n".join(lines[1:end]))
        extensions = tuple(str(ext).lower() for ext in settings["extensions"])
        temperature = float(settings["temperature"])
    except (tomllib.TOMLDecodeError, KeyError, TypeError, ValueError) as error:
        raise ProfileError(f"{name}.md has broken settings: {error}") from error
    prompt = "\n".join(lines[end + 1 :]).strip()
    if not extensions or not prompt or not 0 <= temperature <= 1:
        raise ProfileError(f"{name}.md needs extensions, a temperature from 0 to 1 and a prompt.")
    return Profile(name, extensions, temperature, prompt)


@cache
def profiles() -> dict[str, Profile]:
    """Every profile that ships with TOTO, by name."""
    folder = resources.files(__name__)
    found = {}
    for item in sorted(folder.iterdir(), key=lambda entry: entry.name):
        if item.name.endswith(".md"):
            name = item.name.removesuffix(".md")
            found[name] = parse_profile(name, item.read_text(encoding="utf-8"))
    return found


def best_fit(files: list[str]) -> str | None:
    """The one specialist whose file types match most of `files`; None if none or a tie."""
    scores = {
        name: sum(profile.fits(file) for file in files)
        for name, profile in profiles().items()
        if name != "tests"  # tests share .py with python; the planner chooses between them
    }
    best = max(scores.values())
    winners = [name for name, score in scores.items() if score == best]
    return winners[0] if best and len(winners) == 1 else None
