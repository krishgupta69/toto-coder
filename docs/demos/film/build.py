"""Render the TOTO Coder promo with the claude-animation-skills kit (MIT, by Artem Novitckii).

    ANIM_KIT=<claude-animation-skills>/kit python build.py toto.film.json [--snap 1.5,3.2]

The kit needs GSAP and three.js once: bash <claude-animation-skills>/kit/setup.sh
"""

import json
import os
import sys
import tempfile
from pathlib import Path

import timeline

HERE = Path(__file__).resolve().parent
KIT = Path(os.environ["ANIM_KIT"]).resolve()
os.environ["HYPERFRAMES_NO_TELEMETRY"] = os.environ["DO_NOT_TRACK"] = "1"
sys.path.insert(0, str(KIT))
import anim  # noqa: E402

TIME = timeline.timetable()
SECONDS = TIME["DUR"]
# toto: how many of the runs passed their hidden tests, from docs/RESULTS.md
DEFAULTS = {"toto": 0, "runs": 33, "cta": ""}


def assemble() -> str:
    """The page: our film, and our street behind the kit's own 3D modelling code."""
    read = lambda name: (HERE / name).read_text(encoding="utf-8")  # noqa: E731
    ps2 = (KIT.parent / "skills" / "ps2" / "template.html").read_text(encoding="utf-8")
    style = ps2[ps2.index('import * as THREE from "three";') : ps2.index("END OF THE STYLE KIT")]
    street = style[: style.rindex("\n")] + "\n{\n" + read("ink.js") + read("street.js") + "\n}"
    return read("film.html").replace("__TIME__", json.dumps(TIME)).replace("__STREET__", street)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        page = Path(folder) / "page.html"
        page.write_text(assemble(), encoding="utf-8")
        anim.build(page, DEFAULTS, duration=lambda spec: SECONDS, three=True)
