"""Sound for the TOTO Coder promo: the voices, the effects and the music, all made on this computer.

    uv run --no-project --with numpy python sound.py video.mp4 out.mp4
    uv run --no-project --with numpy python sound.py video.mp4 out.mp4 --music song.mp3 --drop 62.4

The voices come from voice.py. With --music, your song replaces the built-in one. --drop is the
second in your song where the big hit lands; it is lined up with the TOTO logo at 63.75 s.
"""

import argparse
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
import timeline

T = timeline.timetable()
S, AT, EV, BEAT, BAR, DUR, SNAP = (
    T[k] for k in ("scenes", "at", "events", "BEAT", "BAR", "DUR", "snap")
)
SR, LOGO = 44100, S["logo"]
N = int(SR * DUR)
rng = np.random.default_rng(7)


def times(seconds):
    return np.arange(int(SR * seconds)) / SR


def put(track, sound, at, gain=1.0, pan=0.0):
    start = int(at * SR)
    if start >= N:
        return
    sound = sound[: N - start] * gain
    track[0, start : start + len(sound)] += sound * min(1, 1 - pan)
    track[1, start : start + len(sound)] += sound * min(1, 1 + pan)


def band(x, low, high):
    """Keep only the frequencies between low and high, with soft edges."""
    f = np.fft.rfftfreq(len(x), 1 / SR)
    keep = 1 / (1 + (low / np.maximum(f, 1)) ** 4) / (1 + (f / high) ** 4)
    return np.fft.irfft(np.fft.rfft(x) * keep, len(x))


def noise(seconds, low, high):
    x = band(rng.standard_normal(int(SR * seconds)), low, high)
    return x / np.abs(x).max()


def boom(seconds=1.6, low=38, start=150):
    t = times(seconds)
    f = low + (start - low) * np.exp(-t * 22)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.2 / seconds * 1.6)
    return np.tanh(1.8 * body) + 0.35 * noise(seconds, 60, 2500) * np.exp(-t * 26)


def kick():
    t = times(0.32)
    f = 46 + 130 * np.exp(-t * 45)
    return np.tanh(2.2 * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9))


def hat(length=0.05):
    t = times(length)
    return noise(length, 7000, 15000) * np.exp(-t * 70)


def drum():  # a big skin drum, like a dhol or taiko
    t = times(0.6)
    f = 78 + 60 * np.exp(-t * 30)
    skin = np.sin(2 * np.pi * np.cumsum(f) / SR) + 0.4 * np.sin(
        2 * np.pi * 1.59 * np.cumsum(f) / SR
    )
    return skin * np.exp(-t * 8) + 0.5 * noise(0.6, 200, 1800) * np.exp(-t * 32)


def saw(freq, seconds, cutoff, detune=0.004):
    t = times(seconds)
    x = sum(
        2 * ((freq * d * t + p) % 1) - 1
        for d, p in ((1 - detune, 0.1), (1, 0.4), (1 + detune, 0.7))
    )
    return band(x / 3, 25, cutoff)


def choir(freq, seconds):  # voices singing "aa": many slightly different saws through vowel shapes
    t = times(seconds)
    x = np.zeros_like(t)
    for _ in range(7):
        wobble = 1 + 0.004 * np.sin(2 * np.pi * rng.uniform(4.5, 6) * t + rng.uniform(0, 6))
        phase = np.cumsum(freq * (1 + rng.normal(0, 0.003)) * wobble) / SR
        x += 2 * ((phase + rng.uniform()) % 1) - 1
    voice = (
        band(x, 550, 850)
        + 0.7 * band(x, 1000, 1350)
        + 0.3 * band(x, 2500, 3100)
        + 0.25 * band(x, 100, 400)
    )
    fade = np.minimum(1, t / 0.12) * np.minimum(1, (seconds - t) / 0.4)
    return voice / np.abs(voice).max() * fade


def note(name):
    return 440 * 2 ** (
        (
            {"C": 0, "D": 2, "Eb": 3, "F": 5, "G": 7, "A": 9, "Bb": 10}[name[:-1]]
            + 12 * int(name[-1])
            - 57
        )
        / 12
    )


def step(heel):  # one shoe on stone
    t = times(0.09)
    return noise(0.09, 180, heel) * np.exp(-t * 60) + 0.5 * np.sin(2 * np.pi * 95 * t) * np.exp(
        -t * 50
    )


def ping(freq, seconds=0.55, fall=9):
    t = times(seconds)
    return np.sin(2 * np.pi * freq * t) * np.exp(-t * fall)


def paper(seconds=0.24):  # a sheet swept across the page
    t = times(seconds)
    return noise(seconds, 900, 7000) * np.sin(np.pi * t / seconds) ** 2


def code(seconds=0.42):  # a curtain of falling code: tiny digital clicks, high to low
    out = noise(seconds, 1800, 9000) * np.sin(np.pi * times(seconds) / seconds) ** 2 * 0.35
    for k in range(34):
        at = int(k / 34 * (seconds - 0.05) * SR)
        tick = np.sign(ping(rng.uniform(0.7, 1.3) * 3600 * 0.25 ** (k / 34), 0.045, 60))
        out[at : at + len(tick)] += 0.4 * tick * np.exp(-times(0.045) * 70)
    return out


def rainfall(seconds):  # a steady hiss, and single drops close by
    out = noise(seconds, 900, 7500) * 0.6
    for _ in range(int(seconds * 34)):
        drop = ping(rng.uniform(1400, 4200), 0.03, 130) * rng.uniform(0.1, 0.5)
        at = rng.integers(0, len(out) - len(drop))
        out[at : at + len(drop)] += drop
    return out


def thunder(seconds=3.4):
    t = times(seconds)
    roll = (
        noise(seconds, 28, 210) * (0.65 + 0.35 * np.sin(2 * np.pi * 2.3 * t + 1)) * np.exp(-t * 1.1)
    )
    return 1.3 * roll + noise(seconds, 300, 5000) * np.exp(-t * 11) * 0.8


def stamp():
    t = times(0.2)
    return noise(0.2, 120, 2600) * np.exp(-t * 38) + 0.9 * np.sin(2 * np.pi * 105 * t) * np.exp(
        -t * 26
    )


def chirp(up, seconds=0.16):  # a tiny coder's voice
    t = times(seconds)
    f = 760 + (520 if up else -380) * t / seconds
    return np.sign(np.sin(2 * np.pi * np.cumsum(f) / SR)) * 0.5 * np.exp(-t * 14)


def voices():
    out, big = np.zeros((2, N)), np.zeros(N)
    over_choir = ("toto", "home", "city", "out")  # lines that have the loudest music under them
    for name, line in T["say"].items():
        with wave.open(str(timeline.HERE / "voice" / f"{name}.wav")) as f:
            rate, x = f.getframerate(), np.frombuffer(f.readframes(f.getnframes()), "<i2") / 32768
        x = np.interp(np.arange(int(len(x) / rate * SR)) / SR, np.arange(len(x)) / rate, x)
        x = band(x, 75 if line["who"] == "guide" else 110, 11500)
        x += 0.35 * band(x, 2600, 6500)  # a little more edge, so words survive a phone speaker
        loud = np.abs(x) > 0.05 * np.abs(x).max()
        x = (
            np.tanh(x / np.sqrt((x[loud] ** 2).mean()) * 0.32) * 1.22
        )  # every line equally loud, peaks rounded off
        put(
            out,
            x,
            AT[name],
            0.95 if name in over_choir else 0.72,
            -0.06 if line["who"] == "guide" else 0.08,
        )
        start = int(AT[name] * SR)
        room = 0.26 if SNAP < AT[name] < S["choose"] or name in ("wake", "toto", "home") else 0.07
        big[start : start + len(x)] += x[: N - start] * room
    for side in range(2):  # the echo of a room, longer once the city shows what it is
        tail = band(rng.standard_normal(int(SR * 1.5)) * np.exp(-times(1.5) * 4.2), 250, 4500)
        size = 2 ** int(np.ceil(np.log2(N + len(tail))))
        wet = np.fft.irfft(
            np.fft.rfft(big, size) * np.fft.rfft(tail / np.sqrt((tail**2).sum()), size), size
        )[:N]
        out[side] += 0.30 * wet
    return out


def ducking(voice, depth):
    """How far to turn the rest down: quickly when someone speaks, slowly back up after."""
    hop = SR // 200
    level = np.sqrt((voice[0][: N // hop * hop].reshape(-1, hop) ** 2).mean(axis=1))
    want, now, out = np.clip(level / 0.05, 0, 1), 0.0, np.zeros(len(level))
    for i, w in enumerate(want):
        now += (w - now) * (0.12 if w > now else 0.012)
        out[i] = now
    return 1 - depth * np.interp(np.arange(N) / hop, np.arange(len(out)), out)


def street_effects(fx):
    start, walk = S["street"], SNAP - S["street"]
    t = times(walk)
    page = 1 - 0.8 * (
        (t + start > AT["duo"] - 0.12) & (t + start < AT["all"] - 0.2)
    )  # quieter on the comic page
    murmur = noise(walk, 220, 900) * (
        0.7 + 0.3 * np.sin(2 * np.pi * 0.31 * t) * np.sin(2 * np.pi * 0.83 * t)
    )
    put(fx, murmur * np.minimum(1, t / 0.5) * page, start, 0.13)  # the crowd
    put(fx, noise(walk, 60, 240) * np.minimum(1, t / 0.5) * page, start, 0.11)  # the city behind it
    for side in (-0.8, 0.8):  # rain, until he snaps his fingers and every drop stops in the air
        put(fx, rainfall(walk) * np.minimum(1, t / 0.4) * page, start, 0.20, side)
    put(fx, thunder(), EV["bolt"], 0.95)
    for i in range(
        int((AT["look"] - start) / 0.534)
    ):  # their steps, one every half stride, and the crowd's
        at = start + i * 0.534
        if AT["duo"] - 0.2 < at < AT["all"] - 0.3:
            continue
        put(fx, step(2600), at, 0.30, -0.2)
        put(fx, step(3600), at + 0.18, 0.20, 0.2)
        for _ in range(3):
            put(fx, step(1800), at + rng.uniform(0, 0.5), 0.08, rng.uniform(-0.9, 0.9))
    put(fx, code(), AT["duo"] - 0.29, 0.5)
    put(fx, boom(1.6, 30, 110), AT["duo"], 0.8)  # two giants rise
    for i in range(86):  # and 86 of every 100 dollars go to them
        at = EV["take"] + 1.15 * (i / 86) ** 0.9
        put(fx, ping(1500 + 9 * i, 0.05, 80), at, 0.13, 0.9 * (i / 43 - 1))
    put(fx, boom(1.8, 34, 160), EV["take"] + 1.15, 0.9)
    put(fx, stamp(), EV["take"] + 1.15, 0.8)
    for name, size in (("p20", 0.35), ("p100", 0.65), ("p200", 1.0)):  # the price towers
        put(fx, stamp(), AT[name], 0.4 + 0.5 * size)
        put(fx, boom(1.0 + size, 44 - 10 * size, 160), AT[name], 0.7 * size)
    put(fx, stamp(), AT["p200"] + 0.6 * T["say"]["p200"]["s"], 0.9)  # a whole year of it
    for name in ("read", "price", "off"):  # a comic panel lands
        put(fx, stamp(), AT[name] - 0.06, 0.75)
    for i in range(4):  # the price goes up
        put(fx, ping(880 * 1.26**i, 0.25, 16), AT["price"] + 0.25 + i * 0.24, 0.2)
    put(fx, stamp(), EV["off"], 0.9)  # the switch
    t = times(0.8)
    put(
        fx,
        np.sin(2 * np.pi * np.cumsum(420 * np.exp(-t * 5)) / SR) * np.exp(-t * 4),
        EV["off"],
        0.35,
    )
    put(fx, noise(0.12, 1400, 6000) * np.exp(-times(0.12) * 55), SNAP, 1.0)
    put(fx, boom(2.6, 34, 170), SNAP, 0.9)
    put(fx, ping(2637, 2.6, 1.6), SNAP + 0.05, 0.05)
    for beat in range(12):  # a heartbeat while everything stands still
        for late, gain in ((0, 0.45), (0.17, 0.3)):
            put(fx, kick(), SNAP + (beat + 1) * BEAT + late, gain)
    for _ in range(170):  # the street turns into code
        at = T["wave"] + 2.1 * rng.uniform() ** 0.8
        put(
            fx,
            ping(rng.choice([1175, 1397, 1760, 2349, 2794]), 0.12, 45),
            at,
            0.07,
            rng.uniform(-0.9, 0.9),
        )


def effects():
    fx = np.zeros((2, N))
    put(fx, noise(0.5, 200, 1800) * np.sin(np.pi * times(0.5) / 0.5), 0.45, 0.3)  # the eye opens
    put(fx, noise(0.42, 300, 5000) * (times(0.42) / 0.42) ** 3, S["street"] - 0.42, 0.45)
    put(fx, boom(1.2), S["street"], 0.5)
    for at in (
        S["choose"],
        S["ask"],
        S["team"],
        S["score"],
        AT["zero"] - 0.1,
        LOGO,
    ):  # code falls across the picture
        put(fx, code(), at - 0.17, 0.5)
    for at in (S["choose"], S["ask"], AT["zero"] - 0.1):
        put(fx, boom(1.2), at, 0.5)
    street_effects(fx)
    put(fx, stamp(), EV["pick"], 0.8)
    put(
        fx, noise(0.55, 300, 5000) * (times(0.55) / 0.55) ** 3, S["ask"] - 0.55, 0.4
    )  # into the red pill
    for start, keys in (
        (AT["just"] + 0.05, 18),
        (AT["just"] + 1.35, 16),
        (AT["just"] + 2.3, 15),
    ):  # typing
        for key in range(keys):
            put(fx, hat(0.025), start + key / 44, 0.28, rng.uniform(-0.4, 0.4))
    for i in range(3):  # the request is cut into jobs, and they fly
        put(fx, noise(0.06, 2500, 9000) * np.exp(-times(0.06) * 50), EV["rip"] + i * 0.06, 0.5)
        put(fx, paper(0.4), EV["fly"] + 0.1 + i * 0.13, 0.35, (i - 1) * 0.5)
        put(fx, chirp(True), EV["fly"] + 0.62 + i * 0.13, 0.12, (i - 1) * 0.5)
    for key in range(
        int((EV["pass"][0] - EV["write"]) / 0.036)
    ):  # code being written on three screens
        put(fx, hat(0.02), EV["write"] + key * 0.036, 0.12, rng.uniform(-0.8, 0.8))
    for at in (*EV["pass"], EV["done"]):  # a test passes
        put(fx, stamp(), at, 0.5)
        put(fx, ping(1175), at, 0.2)
        put(fx, ping(1760), at + 0.08, 0.2)
        put(fx, chirp(True), at + 0.12, 0.12)
    put(fx, np.sign(np.sin(2 * np.pi * 110 * times(0.22))) * 0.5, EV["fail"], 0.2)  # a test fails
    t = times(0.7)  # the old laptop loses power
    zap = noise(0.35, 1500, 9000) * np.repeat(rng.choice([0, 1], 37), 420)[: int(SR * 0.35)]
    put(fx, zap, EV["lost"], 0.5)
    put(
        fx,
        np.sin(2 * np.pi * np.cumsum(900 * np.exp(-t * 6)) / SR) * np.exp(-t * 3),
        EV["lost"],
        0.4,
    )
    put(fx, chirp(False, 0.3), EV["lost"] + 0.15, 0.14)
    put(fx, paper(0.5), EV["move"], 0.45)
    for i in range(33):  # thirty-three tickets, then the stamps
        put(fx, ping(620 + 12 * i, 0.06, 60), S["score"] + 0.1 + i * 0.028, 0.14, (i % 11 - 5) / 8)
    for i in range(23):
        put(fx, stamp(), EV["stamps"] + i * 0.031, 0.2, (i % 11 - 5) / 8)
    put(fx, chirp(False, 0.5), AT["zero"] + 0.35, 0.09)  # a sad cloud
    put(fx, boom(3.2, 32, 190), LOGO, 1.1)
    put(fx, noise(2.8, 2500, 14000) * np.exp(-times(2.8) * 1.8), LOGO, 0.3)
    for i in range(3):
        put(fx, chirp(True), LOGO + 0.62 + i * 0.13, 0.13, (i - 1) * 0.5)
    for at in (AT["home"], AT["home"] + 0.95):
        put(fx, stamp(), at, 0.8)
    put(
        fx, noise(0.4, 200, 1800) * np.sin(np.pi * times(0.4) / 0.4), DUR - 0.42, 0.3
    )  # the eye closes
    return fx


def song():
    m = np.zeros((2, N))
    drone = saw(note("D1"), DUR, 260) + 0.6 * saw(note("A1"), DUR, 320)
    put(m, drone * np.minimum(1, times(DUR) / 0.4), 0, 0.3)
    put(m, choir(note("D4"), BAR), 0, 0.12)
    bass = ("D2", "D2", "Bb1", "C2")
    for bar in range(1, round(SNAP / BAR)):  # the street: a slow, half-speed beat under the talking
        root = note(bass[(bar - 1) % 4])
        put(m, choir(root * 4, BAR), bar * BAR, 0.05)
        put(m, kick(), bar * BAR, 0.55)
        put(m, drum(), bar * BAR + 2 * BEAT, 0.32, -0.2)
        if bar > 6:  # it tightens as he gets to the point
            put(m, drum(), bar * BAR + 3.5 * BEAT, 0.2, 0.25)
        for half in range(8):
            put(
                m,
                saw(root, BEAT / 3, 420) * np.exp(-times(BEAT / 3) * 7),
                bar * BAR + half * BEAT / 2,
                0.34,
            )
    for i, name in enumerate(("D4", "A4", "D5")):  # the city opens up
        put(
            m,
            choir(note(name), S["choose"] - T["wave"] - 0.5 * i),
            T["wave"] + 0.5 * i,
            0.15,
            (i - 1) * 0.4,
        )
    put(m, choir(note("Eb4"), 2 * BAR), S["choose"], 0.12)
    for beat in range(0, 8, 2):
        put(m, drum(), S["choose"] + beat * BEAT, 0.4)
    first, last = round(S["ask"] / BAR), round(LOGO / BAR) - 1
    for bar in range(first, last + 1):
        root = note(bass[(bar - first) % 4])
        for beat in range(4):
            at = bar * BAR + beat * BEAT
            if bar == last and beat == 3:
                break  # the silent beat before the logo
            put(m, kick(), at, 0.72)
            for part in range(1, 4):
                put(
                    m,
                    saw(root, BEAT / 4, 700) * np.exp(-times(BEAT / 4) * 9),
                    at + part * BEAT / 4,
                    0.40,
                )
            if at >= S["team"]:
                put(m, hat(), at + BEAT / 2, 0.2, 0.2)
                put(m, drum(), at + BEAT * (0.75 if beat % 2 else 0.5), 0.28, -0.25)
        if bar * BAR >= S["team"]:
            for voice, gain in ((root * 4, 0.11), (root * 6, 0.08)):
                put(m, choir(voice, BAR if bar < last else BEAT * 3), bar * BAR, gain)
    rise = BEAT * 3
    put(m, noise(rise, 500, 9000) * (times(rise) / rise) ** 2, last * BAR, 0.35)
    for bar, chord in enumerate(
        (("D3", "A3", "D4", "F4"), ("Bb2", "F3", "D4", "F4"), ("D3", "A3", "D4", "A4"))
    ):
        at = LOGO + bar * BAR
        for voice in chord:
            put(m, choir(note(voice), BAR + 0.3), at, 0.2, rng.uniform(-0.4, 0.4))
        put(m, saw(note(chord[0]) / 2, BAR, 420), at, 0.4)
        for beat in range(4 if bar < 2 else 1):
            put(m, kick(), at + beat * BEAT, 0.8)
            for late, gain in ((0, 0.5), (0.5, 0.3), (0.75, 0.38)):
                put(m, drum(), at + (beat + late) * BEAT, gain, 0.3 if late else -0.2)
    m[:, int(SNAP * SR) : int((SNAP + BEAT) * SR)] *= 0.15  # the music drops away when he snaps
    m[:, int(EV["lost"] * SR) : int((EV["lost"] + 0.25) * SR)] *= (
        0.2  # and for a moment when a machine dies
    )
    m[:, int((LOGO - BEAT) * SR) : int(LOGO * SR)] = 0
    return m


def load_song(path, drop):
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "2", "-ar", str(SR), "-"],
        check=True,
        capture_output=True,
    )
    x, m = np.frombuffer(raw.stdout, "<i2").reshape(-1, 2).T / 32768, np.zeros((2, N))
    shift = int((drop - LOGO) * SR)  # the song starts this far in, or waits if it's negative
    part = x[:, max(0, shift) :][:, : N - max(0, -shift)]
    m[:, max(0, -shift) : max(0, -shift) + part.shape[1]] = part
    return m


def level(x, target):
    return x / np.percentile(np.abs(x), 99.7) * target


def mix(music=None, drop=LOGO):
    v = voices()
    rest = level(song() if music is None else load_song(music, drop), 0.80) * ducking(v, 0.74)
    rest += level(effects(), 0.52) * ducking(v, 0.58)
    out = np.tanh(rest) + v
    out = np.tanh(out * 1.12)
    fade = int(SR * 0.3)
    out[:, -fade:] *= np.linspace(1, 0, fade)
    return out * 0.89, v


def save(path, x):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes((x.T * 32767).astype("<i2").tobytes())


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("video", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--music", type=Path)
    p.add_argument("--drop", type=float, default=LOGO)
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        wav = Path(folder) / "sound.wav"
        save(wav, mix(a.music, a.drop)[0])
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(a.video),
            "-i",
            str(wav),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "256k",
        ]
        subprocess.run([*cmd, "-t", str(DUR), "-movflags", "+faststart", str(a.out)], check=True)


if __name__ == "__main__":
    main()
