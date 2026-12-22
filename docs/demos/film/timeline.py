"""The one timetable of the film: scenes on the bars of the music, lines at their real length.

film.html, street.js and sound.py all read it, so picture, mouths and sound cannot drift apart.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BEAT = 60 / 128
BAR = BEAT * 4
# scene, how many bars it lasts
SCENES = [
    ("hook", 1),
    ("street", 20),
    ("choose", 2),
    ("ask", 2),
    ("team", 4),
    ("unplug", 2),
    ("score", 3),
    ("logo", 3),
]
# the lines of each scene: (name, seconds of silence before it)
SPOKEN = {
    "hook": [("wake", 0.16)],
    "street": [
        ("ask", 0.3), ("where", 0.18), ("cloud", 0.16), ("every", 0.2),
        ("nocloud", 0.24), ("someone", 0.16), ("duo", 0.3), ("set", 0.24),
        ("p20", 0.12), ("p100", 0.12), ("p200", 0.12), ("read", 1.0), ("price", 0.16),
        ("off", 0.16), ("all", 0.26), ("look", 0.3), ("city", 0),
        ("out", 0.36),
    ],
    "choose": [("rent", 0.08), ("own", 0.14)],
    "ask": [("just", 0.12)],
    "team": [("split", 0.12), ("tests", 0.2)],
    "unplug": [("dies", 0.42), ("going", 0.3)],
    "score": [("score", 0.14), ("zero", 0)],
    "logo": [("toto", 0.12), ("home", 0.9)],
}  # fmt: skip


def timetable() -> dict:
    say = json.loads((HERE / "voice" / "lines.json").read_text(encoding="utf-8"))
    scenes, room, bar = {}, {}, 0
    for name, bars in SCENES:
        scenes[name] = bar * BAR
        bar += bars
    at, snap = {}, 0.0
    for scene, lines in SPOKEN.items():
        now = scenes[scene]
        for name, gap in lines:
            if name == "city":  # he snaps his fingers on a bar, and lets it sink in
                snap = -(-(now + 0.2) // BAR) * BAR
                now = snap + 1.15
            if name == "zero":
                now = scenes["score"] + BAR * 1.75 + 0.1
            at[name] = round(now + gap, 3)
            now = at[name] + say[name]["s"]
        ends = [*scenes.values(), bar * BAR]
        room[scene] = round(ends[ends.index(scenes[scene]) + 1] - now, 2)
        assert room[scene] > 0.05, f"{scene} runs over"
    split, tests, dead, going = (
        at["split"],
        at["tests"],
        at["dies"] + say["dies"]["s"] - 0.02,
        at["going"],
    )
    # what happens in the team scenes, so a picture and its sound share one moment
    events = {
        "rip": split + 1.0,
        "fly": split + 2.35,
        "write": split + 3.1,
        "pass": [tests + 0.75, tests + 1.95],
        "fail": tests + 1.05,
    }
    events |= {
        "lost": dead,
        "move": going + 0.15,
        "land": going + 0.75,
        "done": going + 1.5,
        "pick": at["own"] + 0.52,
        "off": at["off"] + 0.62,
    }
    events["bolt"] = (
        at["nocloud"] + say["nocloud"]["s"] - 0.08
    )  # lightning, right after "there is no cloud"
    events["take"] = at["duo"] + 0.27 * say["duo"]["s"]  # "eighty-six percent": the money moves
    quiet, best, run = say["score"]["loud"], (0, 0), 0
    for i, v in enumerate(
        quiet[:-6]
    ):  # the longest pause in the score line: the stamps start after it
        run = run + 1 if v < 0.12 else 0
        best = max(best, (run, i + 1))
    events["stamps"] = at["score"] + best[1] / 30
    times = {
        "BEAT": BEAT,
        "BAR": BAR,
        "DUR": bar * BAR,
        "scenes": scenes,
        "snap": snap,
        "wave": snap + 0.32,
    }
    return times | {"events": events, "at": at, "say": say, "room": room}


if __name__ == "__main__":
    t = timetable()
    sys.stdout.write(
        json.dumps({k: t[k] for k in ("DUR", "snap", "room", "events", "at")}, indent=1)
    )
