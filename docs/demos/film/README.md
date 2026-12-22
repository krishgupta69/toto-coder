# The TOTO Coder film

69 seconds, 1080 x 1920, made completely on one computer: the picture, the two voices, the effects and the music.

| File | What it does |
|---|---|
| `timeline.py` | The one timetable. Scenes sit on the bars of the music, lines take their real length. Everything else reads it. |
| `voice.py` | Records the lines with [Kokoro](https://github.com/thewh1teagle/kokoro-onnx), a small speech model (Apache 2.0) that runs offline. |
| `ink.js` | Draws the 3D street: black and green ink with dots for shade, wet stone, lightning, and code leaking through the walls. |
| `street.js` | The town, the people, the rain (which hangs in the air after the snap) and the camera. |
| `film.html` | Every other scene, the captions and the order of the film. |
| `sound.py` | Mixes voices, effects and music, and turns the music down when someone speaks. |
| `build.py` | Puts it all together. |

## Make it again

You need [claude-animation-skills](https://github.com/artemnovitckii/claude-animation-skills) (MIT) and FFmpeg. To record new
lines you also need `kokoro-v1.0.onnx` and `voices-v1.0.bin` from the Kokoro page, in a folder outside this project.

```bash
uv run --no-project --python 3.12 --with kokoro-onnx --with soundfile python voice.py <models folder>
ANIM_KIT=<claude-animation-skills>/kit uv run --no-project python build.py toto.film.json
uv run --no-project --with numpy python sound.py toto.film.mp4 toto-coder-film.mp4
```

The score in the film comes from `toto.film.json` and must match `docs/RESULTS.md`. If it changes, change the spoken line too.

The repo holds a smaller copy (`../toto-coder-film-phone.mp4`, 28 MB) and the README preview (`../toto-coder-film.gif`). The full-size video is 67 MB, so it stays out of git.

## Where the numbers come from

Checked on 23 December 2026. Check them again before you post the film later, because prices and shares move fast.

| In the film | Source |
|---|---|
| "Two companies take 86% of what businesses pay for AI models" (55% and 31%) | [Menlo Ventures, 2026: The State of Enterprise AI](https://menlovc.com/perspective/2026-the-state-of-enterprise-ai/), 3 November 2026. An estimate of what US businesses spend on AI model APIs, from a survey of nearly 400 decision-makers. The two are Anthropic (55%) and OpenAI (31%). Menlo Ventures has invested in Anthropic. |
| $20, $100 and $200 a month | [Claude's price page](https://claude.com/pricing): Pro billed monthly, Max and Ultra. ChatGPT's page showed prices in rupees only: Plus ₹1,999 and Pro from ₹10,699 a month. |
| $2,400 a year | 12 x $200. |
| 23 of 33 test runs passed, no cloud calls | [`docs/RESULTS.md`](../../RESULTS.md) |

The film names no company and shows no real logo.
