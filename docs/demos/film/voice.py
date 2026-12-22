"""The two voices, made on this computer with Kokoro (Apache 2.0).

    uv run --no-project --python 3.12 --with kokoro-onnx --with soundfile python voice.py <models>

Writes voice/<line>.wav (24 kHz) and voice/lines.json: how long each line is, and how loud it is 30
times a second, which moves the mouths and the captions.
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path

import espeakng_loader
import numpy as np
import soundfile as sf
from kokoro_onnx import EspeakConfig, Kokoro

HERE, FPS = Path(__file__).resolve().parent, 30
# blends of Kokoro's own voices, so neither sounds like the stock ones
VOICES = {"guide": {"am_onyx": 0.6, "bm_george": 0.4}, "student": {"am_puck": 0.7, "am_echo": 0.3}}
# name, who, speed, text. Commas and full stops are how you ask for pauses.
LINES = [
    ("wake", "guide", 0.86, "Wake up, coder."),
    ("ask", "guide", 1.0, "You ask an AI for code."),
    ("where", "guide", 0.99, "Ever wonder where your code goes?"),
    ("cloud", "student", 1.05, "Uh... the cloud?"),
    ("every", "guide", 1.02, "The cloud. It's in every app you open."),
    ("nocloud", "guide", 0.94, "But there is no cloud."),
    ("someone", "guide", 0.99, "Just someone else's computers."),
    # the facts behind these lines, and where they come from, are in README.md
    (
        "duo",
        "guide",
        1.02,
        "Two companies take eighty-six percent of what businesses pay for AI models.",
    ),
    ("set", "guide", 1.0, "And they set the price."),
    ("p20", "guide", 1.02, "Twenty dollars a month."),
    ("p100", "guide", 0.98, "A hundred."),
    ("p200", "guide", 0.92, "Two hundred."),
    ("read", "guide", 1.0, "They can read your code."),
    ("price", "guide", 1.0, "Raise the price."),
    ("off", "guide", 0.92, "Switch it off."),
    ("all", "student", 1.0, "All of it?"),
    ("look", "guide", 0.82, "Look again."),
    ("city", "guide", 0.88, "This whole city is a data centre."),
    ("out", "student", 1.0, "So how do I get out?"),
    ("rent", "guide", 0.95, "Keep renting their cloud."),
    ("own", "guide", 0.88, "Or run it on your own."),
    ("just", "guide", 0.95, "Just ask. A new page. A bug fix. A test."),
    (
        "split",
        "guide",
        0.98,
        "Toto splits it into small jobs, and shares them between your own computers.",
    ),
    ("tests", "guide", 0.95, "Every change gets tested."),
    ("dies", "student", 1.05, "What if one dies?"),
    ("going", "guide", 0.9, "The others keep going."),
    ("score", "guide", 0.98, "Thirty-three test runs. Twenty-three passed."),
    ("zero", "guide", 0.86, "Zero calls to the cloud."),
    ("toto", "guide", 0.82, "Toto."),
    ("home", "guide", 0.86, "Your code stays home."),
]


def engine(models: Path) -> Kokoro:
    data = Path(espeakng_loader.get_data_path())
    if len(str(data)) > 100:  # espeak-ng fails on a long path, so it gets a copy at a short one
        short = Path(tempfile.gettempdir()) / "kokoro-espeak-ng-data"
        if not (short / "phontab").exists():
            shutil.copytree(data, short, dirs_exist_ok=True)
        data = short
    config = EspeakConfig(lib_path=espeakng_loader.get_library_path(), data_path=str(data))
    return Kokoro(
        str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"), espeak_config=config
    )


def trim(x: np.ndarray, rate: int) -> np.ndarray:
    loud = np.where(np.abs(x) > 0.012)[0]
    return x[max(0, loud[0] - int(0.015 * rate)) : loud[-1] + int(0.09 * rate)]


def pitch(x: np.ndarray, rate: int) -> float:
    """The usual pitch in Hz, to check that the guide is the deeper one."""
    found = []
    for at in range(0, len(x) - 1200, 600):
        part = x[at : at + 1200] - x[at : at + 1200].mean()
        if np.abs(part).max() < 0.05:
            continue
        same = np.correlate(part, part, "full")[1199:]
        lag = 60 + int(np.argmax(same[60:400]))
        if same[lag] > 0.5 * same[0]:
            found.append(rate / lag)
    return float(np.median(found)) if found else 0.0


def main() -> None:
    k, out, table = engine(Path(sys.argv[1])), HERE / "voice", {}
    out.mkdir(exist_ok=True)
    styles = {
        who: sum(k.get_voice_style(v) * w for v, w in mix.items()) for who, mix in VOICES.items()
    }
    for name, who, speed, text in LINES:
        x, rate = k.create(
            text, voice=styles[who], speed=speed, lang="en-gb" if who == "guide" else "en-us"
        )
        x = trim(np.asarray(x, dtype=np.float32), rate)
        x *= 0.7 / np.abs(x).max()
        sf.write(out / f"{name}.wav", x, rate)
        step = rate // FPS
        loud = [float(np.sqrt((x[i : i + step] ** 2).mean())) for i in range(0, len(x), step)]
        top = max(loud)
        table[name] = {
            "who": who,
            "text": text,
            "s": round(len(x) / rate, 3),
            "loud": [round(v / top, 2) for v in loud],
        }
        sys.stdout.write(
            f"{name:8} {who:8} {len(x) / rate:5.2f} s {pitch(x, rate):4.0f} Hz  {text}\n"
        )
    (out / "lines.json").write_text(json.dumps(table), encoding="utf-8")


main()
