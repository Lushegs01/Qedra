"""Original score and sound design for the QEDRA film, synthesised from scratch and keyed to src/timeline.json.

Writes 48 kHz stereo WAV stems to film/out/audio/:
  vo.wav   narration placed on the timeline (from film/assets/vo/*.mp3)
  me.wav   music and effects
  mix.wav  narration over music and effects, with the music ducked under the voice

Run: python film/audio/score.py   (needs numpy, scipy; ffmpeg on PATH to decode the narration)
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, fftconvolve, sosfilt

FILM = Path(__file__).resolve().parents[1]
TL = json.loads((FILM / "src/timeline.json").read_text())
Q = TL["cues"]
SR = 48_000
DUR = TL["duration"]
N = int(SR * DUR)
rng = np.random.default_rng(1)


def t_axis(n: int) -> np.ndarray:
    return np.arange(n) / SR


def lp(x: np.ndarray, f: float, order: int = 2) -> np.ndarray:
    return sosfilt(butter(order, f, "low", fs=SR, output="sos"), x)


def hp(x: np.ndarray, f: float, order: int = 2) -> np.ndarray:
    return sosfilt(butter(order, f, "high", fs=SR, output="sos"), x)


def bp(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return sosfilt(butter(2, [lo, hi], "band", fs=SR, output="sos"), x)


def env_curve(points: list[tuple[float, float]], n: int = N) -> np.ndarray:
    """Piecewise-linear envelope over the whole film from (time, level) points."""
    ts, vs = zip(*points, strict=True)
    return np.interp(t_axis(n), ts, vs)


def place(buf: np.ndarray, sig: np.ndarray, at: float, gain: float = 1.0, pan: float = 0.0) -> None:
    """Mix a mono or stereo signal into the stereo buffer at time `at`."""
    i = int(at * SR)
    if i >= buf.shape[0]:
        return
    if sig.ndim == 1:
        lgain, rgain = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
        sig = np.stack([sig * lgain * 1.414, sig * rgain * 1.414], axis=1)
    j = min(buf.shape[0], i + sig.shape[0])
    buf[i:j] += sig[: j - i] * gain


def adsr(n: int, a: float, d: float, s: float, r: float) -> np.ndarray:
    t = t_axis(n)
    total = n / SR
    e = np.where(t < a, t / max(a, 1e-4), np.where(t < a + d, 1 - (1 - s) * (t - a) / max(d, 1e-4), s))
    rel = np.clip((total - t) / max(r, 1e-4), 0, 1)
    return e * rel


def saw(f: float, n: int, harmonics: int = 10, detune: float = 0.0) -> np.ndarray:
    t = t_axis(n)
    out = np.zeros(n)
    for k in range(1, harmonics + 1):
        out += np.sin(2 * np.pi * f * (1 + detune) * k * t + k) / k
    return out


def note(name: str) -> float:
    names = {"C": -9, "C#": -8, "Db": -8, "D": -7, "D#": -6, "Eb": -6, "E": -5, "F": -4, "F#": -3, "Gb": -3,
             "G": -2, "G#": -1, "Ab": -1, "A": 0, "A#": 1, "Bb": 1, "B": 2}  # fmt: skip
    pitch, octave = name[:-1], int(name[-1])
    return 440.0 * 2 ** ((names[pitch] + 12 * (octave - 4)) / 12)


def reverb(x: np.ndarray, seconds: float = 3.2, wet: float = 0.35) -> np.ndarray:
    n = int(seconds * SR)
    t = t_axis(n)
    decay = np.exp(-t * 6.9 / seconds)
    out = np.zeros_like(x)
    for ch in range(2):
        ir = rng.standard_normal(n) * decay
        ir = lp(ir, 6000)
        ir /= np.sqrt(np.sum(ir**2))
        out[:, ch] = fftconvolve(x[:, ch], ir)[: x.shape[0]]
    return x * (1 - wet) + out * wet


# ---------------------------------------------------------------------------------------------------------------
# Music
def pad(chords: list[tuple[float, float, list[str], float]]) -> np.ndarray:
    buf = np.zeros((N, 2))
    for start, end, notes, gain in chords:
        n = int((end - start + 2.5) * SR)
        for i, nm in enumerate(notes):
            f = note(nm)
            for d, pan in ((-0.004, -0.6), (0.0, 0.0), (0.0045, 0.6)):
                s = saw(f, n, harmonics=8, detune=d)
                s = lp(s, 900 + 300 * (i % 2))
                e = adsr(n, 1.6, 0.5, 0.85, 2.5)
                place(buf, s * e * gain * 0.05, start, pan=pan)
    return buf


def plucks(start: float, end: float, step: float, seq: list[str], gain_curve) -> np.ndarray:
    buf = np.zeros((N, 2))
    t = start
    i = 0
    while t < end:
        f = note(seq[i % len(seq)])
        n = int(0.5 * SR)
        tt = t_axis(n)
        s = (np.sin(2 * np.pi * f * tt) + 0.3 * np.sin(2 * np.pi * 2 * f * tt)) * np.exp(-tt * 9)
        place(buf, s * gain_curve(t) * 0.12, t, pan=0.5 * np.sin(i * 1.7))
        t += step
        i += 1
    return buf


def kick(gain: float = 1.0) -> np.ndarray:
    n = int(0.45 * SR)
    tt = t_axis(n)
    f = 38 + 70 * np.exp(-tt * 30)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * np.exp(-tt * 7) * gain


def hat(gain: float = 1.0) -> np.ndarray:
    n = int(0.09 * SR)
    s = hp(rng.standard_normal(n), 7000) * np.exp(-t_axis(n) * 60)
    return s * gain


def drums(start: float, end: float, beat: float, k_gain, h_gain) -> np.ndarray:
    buf = np.zeros((N, 2))
    t = start
    i = 0
    while t < end:
        if k_gain(t) > 0:
            place(buf, kick(k_gain(t)), t)
        if h_gain(t) > 0:
            place(buf, hat(h_gain(t)), t + beat / 2, pan=0.3)
        t += beat
        i += 1
    return buf


def drone() -> np.ndarray:
    tt = t_axis(N)
    lvl = env_curve([(0, 0), (0.3, 0.0), (1.5, 0.35), (7, 0.55), (14.8, 0.75), (15.2, 0.25), (22.5, 0.35),
                     (23.4, 0.15), (23.8, 0.7), (30, 0.55), (43, 0.6), (51, 0.5), (61, 0.55), (67.8, 0.7),
                     (68.0, 0.0), (68.45, 0.0), (68.5, 0.9), (74.2, 0.0), (75, 0)])  # fmt: skip
    s = np.sin(2 * np.pi * 36.71 * tt) + 0.5 * np.sin(2 * np.pi * 55.0 * tt + 1) + 0.25 * np.sin(2 * np.pi * 73.42 * tt)
    s *= 1 + 0.08 * np.sin(2 * np.pi * 0.11 * tt)
    m = s * lvl * 0.16
    return np.stack([m, m], axis=1)


def tension() -> np.ndarray:
    buf = np.zeros((N, 2))
    # heartbeat-like low pulses while the request approaches execution
    t = 15.4
    while t < 23.0:
        place(buf, kick(0.55) * 0.9, t)
        place(buf, kick(0.3) * 0.9, t + 0.22)
        t += 0.94
    # a thin high shimmer with slow tremolo
    a, b = 15.2, 23.3
    n = int((b - a) * SR)
    tt = t_axis(n)
    s = np.sin(2 * np.pi * note("A6") * tt) * (0.5 + 0.5 * np.sin(2 * np.pi * 3.1 * tt)) * np.clip(tt / 2, 0, 1)
    s *= np.clip((b - a - tt) / 0.4, 0, 1) * 0.012
    place(buf, s, a, pan=-0.2)
    # riser into the reveal
    n = int(1.4 * SR)
    tt = t_axis(n)
    nz = rng.standard_normal(n)
    r = np.zeros(n)
    for k in range(14):  # stepped band-passed noise rising in pitch
        seg = slice(k * n // 14, (k + 1) * n // 14)
        lo = 300 * 1.25**k
        r[seg] = bp(nz, lo, lo * 1.6)[seg]
    place(buf, r * (tt / 1.4) ** 2 * 0.25, 22.0)
    return buf


def bell(f: float, dur: float = 3.0, idx: float = 2.0) -> np.ndarray:
    n = int(dur * SR)
    tt = t_axis(n)
    mod = np.sin(2 * np.pi * f * 1.41 * tt) * idx * np.exp(-tt * 3)
    return np.sin(2 * np.pi * f * tt + mod) * np.exp(-tt * 1.6)


def impact(depth: float = 1.0, dur: float = 4.0, f0: float = 48) -> np.ndarray:
    n = int(dur * SR)
    tt = t_axis(n)
    f = f0 + 60 * np.exp(-tt * 18)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * (1.4 / dur * 3))
    crack = lp(rng.standard_normal(n), 1800) * np.exp(-tt * 25) * 0.5
    return (body + crack) * depth


def signature(at: float) -> np.ndarray:
    """QEDRA's sonic signature: a reversed swell into a three-note FM bell over a sub hit."""
    buf = np.zeros((N, 2))
    n = int(1.2 * SR)
    sw = bell(note("D5"), 1.2, 3)[::-1] * np.linspace(0, 1, n) ** 2
    sw[-int(0.03 * SR) :] *= np.linspace(1, 0, int(0.03 * SR))
    place(buf, sw * 0.12, at - 1.2)
    for k, nm in enumerate(["D5", "A5", "E6"]):
        place(buf, bell(note(nm), 3.5) * 0.10, at + k * 0.17, pan=(k - 1) * 0.5)
    place(buf, impact(0.6, 3.0, 42), at)
    return buf


def blip(f: float, dur: float = 0.08, gain: float = 0.1, shape: str = "sine") -> np.ndarray:
    n = int(dur * SR)
    tt = t_axis(n)
    s = np.sin(2 * np.pi * f * tt) if shape == "sine" else np.sign(np.sin(2 * np.pi * f * tt)) * 0.5
    return lp(s, 5000) * np.exp(-tt * 40 / dur * 0.1) * np.clip((dur - tt) / 0.01, 0, 1) * gain


def whoosh(dur: float, lo: float, hi: float, gain: float) -> np.ndarray:
    n = int(dur * SR)
    tt = t_axis(n)
    nz = rng.standard_normal(n)
    out = np.zeros(n)
    steps = 20
    for k in range(steps):
        seg = slice(k * n // steps, (k + 1) * n // steps)
        f = lo * (hi / lo) ** (k / steps)
        out[seg] = bp(nz, f, f * 1.5)[seg]
    return out * np.sin(np.pi * tt / dur) ** 2 * gain


def deny_sound() -> np.ndarray:
    """Restrained and final: a low two-tone (a falling semitone) through a closing filter, over a soft impact."""
    n = int(1.6 * SR)
    tt = t_axis(n)
    tone = np.where(tt < 0.16, np.sin(2 * np.pi * note("D3") * tt), np.sin(2 * np.pi * note("C#3") * tt))
    tone += 0.4 * np.where(tt < 0.16, np.sin(2 * np.pi * note("D4") * tt), np.sin(2 * np.pi * note("C#4") * tt))
    tone = lp(tone * np.exp(-tt * 3.2), 900)
    return tone * 0.35 + impact(0.45, 1.6, 40)


def allow_sound() -> np.ndarray:
    n = int(2.2 * SR)
    out = np.zeros(n)
    for k, nm in enumerate(["D5", "A5"]):
        b = bell(note(nm), 2.2 - k * 0.12, 1.0)
        out[int(k * 0.12 * SR) : int(k * 0.12 * SR) + len(b)] += b[: n - int(k * 0.12 * SR)]
    return out * 0.11


def build_me() -> np.ndarray:
    me = np.zeros((N, 2))
    me += drone()
    # harmony
    me += pad([
        (0.4, 7.2, ["D3", "A3", "E4", "F4"], 0.8),
        (7.0, 11.0, ["Bb2", "F3", "A3", "D4"], 0.9),
        (10.9, 15.1, ["G2", "D3", "F3", "Bb3"], 1.0),
        (23.5, 30.4, ["D3", "A3", "E4", "F4"], 0.7),
        (30.3, 43.2, ["D3", "A3", "F4"], 0.45),
        (43.2, 47.2, ["Bb2", "F3", "D4"], 0.6),
        (47.1, 51.3, ["F2", "C3", "A3", "F4"], 0.6),
        (51.2, 56.2, ["F2", "C3", "A3", "E4"], 0.8),
        (56.1, 61.1, ["C3", "G3", "E4", "D4"], 0.8),
        (61.0, 64.6, ["Bb2", "F3", "A3", "D4"], 0.8),
        (64.5, 68.0, ["D3", "A3", "E4", "F#4"], 0.85),
    ])  # fmt: skip
    beat = 60 / 96
    me += plucks(7.0, 15.0, beat / 4, ["D5", "A4", "F5", "A4", "E5", "A4", "D5", "C5"],
                 lambda t: 0.25 + 0.75 * np.clip((t - 7) / 7, 0, 1) * (1 if t < 14.85 else 0))  # fmt: skip
    me += plucks(51.4, 61.0, beat / 4, ["F5", "C5", "A4", "C5", "E5", "C5", "G5", "C5"],
                 lambda t: 0.45 if t < 60.6 else 0)  # fmt: skip
    me += plucks(30.6, 43.0, beat / 2, ["A5", "D5", "A5", "E5"], lambda t: 0.18)
    me += drums(7.0, 15.0, beat, lambda t: 0.5 + 0.4 * (t - 7) / 8 if t < 14.9 else 0,
                lambda t: 0.06 if t > 10.9 and t < 14.9 else 0)  # fmt: skip
    me += drums(51.4, 61.0, beat, lambda t: 0.55 if t < 60.5 else 0, lambda t: 0.05 if t < 60.5 else 0)
    me += tension()
    me += signature(Q["signature"])
    # effects
    sw = whoosh(2.2, 120, 2400, 0.05) + np.sin(2 * np.pi * np.cumsum(np.linspace(180, 880, int(2.2 * SR))) / SR) * np.sin(np.linspace(0, np.pi, int(2.2 * SR))) * 0.03  # fmt: skip
    place(me, sw, Q["activation"] - 1.4)
    place(me, impact(0.8, 3.5, 40), 0.25)  # the opening pulse
    for k in range(2):
        place(me, blip(1250, 0.06, 0.07), Q["tool_pay"] + k * 0.09, pan=-0.6)
    for k in range(3):
        place(me, blip(1700, 0.035, 0.06), Q["tool_call"] + k * 0.07, pan=0.0)
    place(me, blip(820, 0.12, 0.08), Q["tool_sys"], pan=0.6)
    place(me, bell(note("A6"), 2.0, 0.6) * 0.035, Q["boundary"])
    place(me, whoosh(1.3, 300, 3000, 0.10), Q["request"] - 0.3)
    clamp_ = impact(0.55, 1.4, 55) + np.pad(blip(2400, 0.02, 0.12, "square"), (0, int(1.4 * SR) - int(0.02 * SR)))
    place(me, clamp_, Q["intercept"])
    place(me, whoosh(0.9, 2000, 200, 0.06), Q["ui_in"] - 0.4)
    place(me, blip(1500, 0.05, 0.06), Q["request_received"])
    for k in range(18):  # policy evaluation: fine processing ticks
        place(
            me,
            blip(2200 + 300 * (k % 3), 0.012, 0.05 * (0.5 + k / 36)),
            Q["eval_start"] + 0.3 + k * 0.14,
            pan=np.sin(k),
        )
    place(me, deny_sound(), Q["deny"])
    place(me, impact(0.5, 2.5, 36), Q["proof"])
    for k in range(5):
        place(me, blip(980, 0.03, 0.05), Q["state_check"] + k * 0.32 + 0.35)
    place(me, blip(1500, 0.05, 0.06), Q["allow_request"])
    place(me, allow_sound(), Q["allow"])
    place(me, blip(note("A5"), 0.09, 0.07) + 0, Q["confirmed"])
    place(me, blip(note("D6"), 0.12, 0.06), Q["confirmed"] + 0.11)
    place(me, whoosh(1.6, 200, 4000, 0.07), Q["pass_through"] - 0.6)
    place(me, whoosh(1.0, 3000, 300, 0.04), Q["z3_in"] - 0.2)
    for k, nm in enumerate(["E6", "A6", "D7", "F#6"]):
        place(me, bell(note(nm), 1.6, 0.4) * 0.03, Q["z3_result"] + k * 0.05, pan=(k - 1.5) * 0.4)
    for k in range(3):
        place(me, blip(1100, 0.03, 0.04), Q["statements"] + k * 0.55)
    # terminal lines appearing: barely-there ticks
    for tt in (30.9, 31.15, 31.45, 37.6, 38.2, 51.1, 51.3, 54.6, 56.5, 57.0):
        place(me, blip(3000, 0.008, 0.025), tt)
    # the end: a hard cut to black, one final impact, a controlled sub-bass decay, silence
    cut = int(Q["black"] * SR)
    fade = int(0.25 * SR)
    me[cut - fade : cut] *= np.linspace(1, 0, fade)[:, None]
    me[cut:] = 0
    place(me, impact(1.1, 6.0, 34), Q["final_impact"])
    for k, nm in enumerate(["D4", "A4"]):
        place(me, bell(note(nm), 5.0, 0.5) * 0.05, Q["final_impact"] + 0.02 + k * 0.03, pan=(k - 0.5))
    place(me, bell(note("A6"), 1.5, 0.3) * 0.02, Q["cta"])
    me = reverb(me, 3.4, 0.3)
    end = int(74.4 * SR)
    me[end:] *= 0
    me[int(72.4 * SR) : end] *= np.linspace(1, 0, end - int(72.4 * SR))[:, None] ** 2
    return me


def load_vo() -> np.ndarray:
    vo = np.zeros((N, 2))
    for line in TL["vo"]:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(FILM / f"assets/vo/{line['id']}.mp3"), "-f", "f32le",
                              "-ac", "1", "-ar", str(SR), "-"], capture_output=True, check=True).stdout  # fmt: skip
        s = np.frombuffer(raw, dtype=np.float32).astype(np.float64)
        s = hp(s, 70)
        place(vo, s, line["start"], gain=0.707)
    # a touch of room so the voice sits in the space, kept dry
    return reverb(vo, 0.8, 0.06)


def rms_env(x: np.ndarray, win: float = 0.25) -> np.ndarray:
    m = np.abs(x).mean(axis=1)
    k = int(win * SR)
    e = np.convolve(m, np.ones(k) / k, mode="same")
    return e / (e.max() + 1e-9)


def write(path: Path, x: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(path, SR, np.clip(x, -1, 1).astype(np.float32))


def main() -> None:
    out = FILM / "out/audio"
    vo = load_vo()
    me = build_me()
    me = me / (np.abs(me).max() + 1e-9) * 0.7
    duck = 1 - 0.55 * np.clip(rms_env(vo) * 4, 0, 1)
    mix = vo * 1.0 + me * duck[:, None] * 0.75
    peak = np.abs(mix).max()
    mix = mix / peak * 0.89  # -1 dBFS peak
    vo_out = vo / peak * 0.89
    me_out = me * 0.75 / peak * 0.89
    write(out / "vo.wav", vo_out)
    write(out / "me.wav", me_out)
    write(out / "mix.wav", mix)
    print("wrote", out)


if __name__ == "__main__":
    main()
