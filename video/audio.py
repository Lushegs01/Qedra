"""Sound design for the Qedra launch film, synthesised from scratch (numpy only) and synced to the film's cues.

usage: python3 audio.py cues.json sound.wav

film.js exports every cue (keystrokes, verdicts, wipes, impacts) with its time; this script places a synthesised
sound at each, lays a low drone under the cold open, a 75 BPM pulse under the product scenes (one beat per row of the
live scenario, 0.8 s), drops out for the closing line, and ends on a resolved chord. The result is loudness-normalised
to -14 LUFS with ffmpeg.
"""

from __future__ import annotations

import json
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

SR = 48_000
rng = np.random.default_rng(20261216)


def t_axis(d: float) -> np.ndarray:
    return np.arange(int(d * SR)) / SR


def env(d: float, a: float = 0.005, decay: float = 0.2, shape: float = 1.0) -> np.ndarray:
    t = t_axis(d)
    e = np.minimum(1.0, t / max(a, 1e-4)) * np.exp(-np.maximum(0.0, t - a) / decay) ** shape
    tail = int(min(len(t), 0.01 * SR))  # avoid clicks at the end
    if tail:
        e[-tail:] *= np.linspace(1, 0, tail)
    return e


def band(n: int, lo: float, hi: float) -> np.ndarray:
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    mask = 1.0 / (1 + ((f - (lo + hi) / 2) / max(1.0, (hi - lo) / 2)) ** 4)
    out = np.fft.irfft(spec * mask, n)
    return out / (np.abs(out).max() + 1e-9)


def sine(f: float | np.ndarray, d: float, phase: float = 0.0) -> np.ndarray:
    t = t_axis(d)
    if np.isscalar(f):
        return np.sin(2 * np.pi * f * t + phase)
    return np.sin(2 * np.pi * np.cumsum(f) / SR + phase)


def warm(f: float, d: float, detune: float = 0.0) -> np.ndarray:
    """A soft, slightly detuned tone: a few harmonics rolled off 1/n^2."""
    x = np.zeros(int(d * SR))
    for n in range(1, 7):
        for dt in (-detune, detune) if detune else (0.0,):
            x += sine(f * n * (1 + dt), d, phase=rng.uniform(0, 6.28)) / n**2
    return x / 2.2


def note(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


class Mix:
    def __init__(self, seconds: float):
        self.L = np.zeros(int(seconds * SR) + SR * 4)
        self.R = np.zeros_like(self.L)
        self.verb = np.zeros_like(self.L)  # mono send to the reverb

    def add(self, t: float, x: np.ndarray, gain: float = 1.0, pan: float = 0.0, verb: float = 0.15) -> None:
        i = int(t * SR)
        if i < 0:
            x, i = x[-i:], 0
        j = min(len(self.L), i + len(x))
        x = x[: j - i] * gain
        self.L[i:j] += x * np.sqrt(0.5 * (1 - pan))
        self.R[i:j] += x * np.sqrt(0.5 * (1 + pan))
        self.verb[i:j] += x * verb


# ---- the sound palette ----------------------------------------------------------------------------------------
def s_key(v: float, soft: bool) -> np.ndarray:
    d = 0.045
    x = band(int(d * SR), 2500 + 2500 * v, 7000) * env(d, 0.0005, 0.006)
    x += 0.35 * sine(900 + 500 * v, d) * env(d, 0.0005, 0.012)
    return x * (0.5 if soft else 1.0)


def s_tick(v: float = 1.0) -> np.ndarray:
    d = 0.12
    return (sine(1760, d) * env(d, 0.001, 0.025) + 0.5 * band(int(d * SR), 3000, 9000) * env(d, 0.0005, 0.004)) * v


def s_whoosh(v: float = 1.0) -> np.ndarray:
    d, n = 1.1, int(1.1 * SR)
    out = np.zeros(n)
    blocks = 18
    size = n // blocks * 2
    for k in range(blocks):
        c = 300 * (12 ** (k / blocks))
        x = band(size, c * 0.6, c * 1.6) * np.hanning(size)
        s = k * n // blocks - size // 4
        a, b = max(0, s), min(n, s + size)
        out[a:b] += x[a - s : b - s]
    t = t_axis(d)
    shape = np.minimum(1, t / 0.32) ** 2 * np.exp(-np.maximum(0, t - 0.32) / 0.18)
    return out * shape * v * 0.9


def s_sub(f0: float, f1: float, d: float, decay: float) -> np.ndarray:
    t = t_axis(d)
    f = f1 + (f0 - f1) * np.exp(-t / 0.08)
    return sine(f, d) * env(d, 0.002, decay)


def s_impact(v: float = 1.0, tone: int = 0) -> np.ndarray:
    d = 3.2
    x = 1.0 * s_sub(110, 41, d, 0.9)
    x += 0.5 * band(int(d * SR), 60, 900) * env(d, 0.001, 0.09)
    x += 0.25 * band(int(d * SR), 2000, 9000) * env(d, 0.0005, 0.02)
    if tone == 1:  # HOLD: an unresolved fifth over a minor second, held
        for m, g in ((57, 0.22), (64, 0.16), (58, 0.08)):
            x += g * warm(note(m), d, 0.002) * env(d, 0.01, 1.2)
    if tone in (2, 3):  # the closing line: clean bell chords, the second one higher
        chord = (69, 73, 76, 81) if tone == 2 else (71, 76, 80, 83)
        x = 0.6 * s_sub(90, 45, d, 0.7)
        for m in chord:
            x += 0.16 * (sine(note(m), d) + 0.3 * sine(note(m) * 2.01, d)) * env(d, 0.002, 1.1)
    return x * v


def s_verdict(kind: str, v: float = 1.0) -> np.ndarray:
    d = 0.6
    if kind == "allow":  # bright, consonant
        x = sum(g * sine(note(m), d) for m, g in ((88, 0.5), (95, 0.25))) * env(d, 0.002, 0.09)
        return x * 0.55 * v
    if kind == "deny":  # low and closed
        x = sum(sine(130 * k, d) / k for k in (1, 3, 5, 7)) * env(d, 0.002, 0.08)
        return (0.5 * x + 0.7 * s_sub(140, 60, d, 0.12)) * 0.75 * v
    # hold: two short pulses, a tritone apart: waiting
    x = np.zeros(int(d * SR))
    for k, m in enumerate((76, 70)):
        p = sine(note(m), 0.16) * env(0.16, 0.002, 0.045)
        i = int(k * 0.11 * SR)
        x[i : i + len(p)] += p
    return x * 0.6 * v


def s_riser(d: float) -> np.ndarray:
    t = t_axis(d)
    f = 110 * 2 ** (2.5 * t / d)
    x = 0.3 * sine(f, d) + 0.15 * sine(f * 1.5, d)
    x += 0.5 * band(len(t), 1500, 8000) * (t / d) ** 2
    return x * (t / d) ** 2.2


def s_pad(midis: tuple[float, ...], d: float, attack: float = 0.9, release: float = 1.2) -> np.ndarray:
    t = t_axis(d)
    x = sum(warm(note(m), d, 0.003) for m in midis) / len(midis)
    e = np.minimum(1, t / attack) * np.minimum(1, np.maximum(0, (d - t) / release))
    return x * e


def s_glint() -> np.ndarray:
    d = 1.2
    return sum(sine(f, d) * env(d, 0.001, 0.25 / k) for k, f in enumerate((2793, 3520, 4186, 5274), 1)) * 0.25


def s_shimmer(d: float) -> np.ndarray:
    x = np.zeros(int((d + 0.3) * SR))
    for _ in range(int(d * 55)):
        f = note(rng.choice([81, 84, 86, 88, 91, 93, 96]))
        g = sine(f, 0.2) * env(0.2, 0.001, 0.035) * rng.uniform(0.2, 0.6)
        i = int(rng.uniform(0, d) * SR)
        x[i : i + len(g)] += g
    return x * 0.35


def s_resolve() -> np.ndarray:
    x = np.zeros(int(1.4 * SR))
    for k, m in enumerate((69, 73, 76, 81)):
        g = (sine(note(m), 0.9) + 0.2 * sine(note(m) * 2, 0.9)) * env(0.9, 0.002, 0.22)
        i = int(k * 0.07 * SR)
        x[i : i + len(g)] += g
    return x * 0.22


def s_kick() -> np.ndarray:
    return s_sub(150, 46, 0.5, 0.16) + 0.12 * band(int(0.5 * SR), 2000, 6000) * env(0.5, 0.0005, 0.003)


def s_hat(v: float) -> np.ndarray:
    return band(int(0.08 * SR), 6000, 14000) * env(0.08, 0.0005, 0.012) * v


# ---- arrangement ----------------------------------------------------------------------------------------------
def build(cues: list[dict], end: float) -> tuple[np.ndarray, np.ndarray]:
    m = Mix(end + 2)

    # cold open: a low drone with a slow swell into the verdict
    d0 = 11.0
    drone = (0.6 * sine(55, d0) + 0.3 * sine(82.41, d0) + 0.12 * sine(110.3, d0)) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.21 * t_axis(d0)))
    drone *= np.minimum(1, t_axis(d0) / 2.5) * np.minimum(1, (d0 - t_axis(d0)) / 0.3) * (1 + 0.8 * (t_axis(d0) / d0) ** 3)
    m.add(0, drone, 0.085, verb=0.05)

    # the mark: a pad that carries into the product scenes
    m.add(17.45, s_pad((45, 52, 59, 60, 64), 5.0, 1.2, 1.8), 0.17, verb=0.4)

    # the pulse: 75 BPM, locked to the scenario rows (22.0 + 0.8 k)
    beat, start, stop = 0.8, 21.2, 58.4
    k = 0
    while start + k * beat < stop:
        tb = start + k * beat
        ducked = any(c["kind"] == "impact" and 0 <= tb - c["t"] < 1.5 for c in cues)
        m.add(tb, s_kick(), 0.3 * (0.35 if ducked else 1), verb=0.03)
        for h in (1, 2, 3):
            m.add(tb + h * beat / 4, s_hat(0.6 if h == 2 else 0.3), 0.18, pan=0.25 if h % 2 else -0.25, verb=0.02)
        k += 1
    # harmony under the pulse: four bars per chord, Am - F - C - G - Am
    prog = [(45, 57, 60, 64), (41, 57, 60, 65), (48, 55, 60, 64), (43, 55, 59, 62), (45, 57, 60, 64), (41, 57, 60, 65)]
    for i, ch in enumerate(prog):
        t0 = start + i * 4 * beat * 2
        if t0 >= stop:
            break
        m.add(t0, s_pad(ch, min(8 * beat + 0.6, stop - t0 + 0.6), 1.4, 1.0), 0.07, verb=0.35)

    # the close: silence for the line, then the resolved chord
    m.add(62.9, s_pad((45, 52, 57, 61, 64, 71), end - 62.9 + 0.5, 1.6, 1.6), 0.15, verb=0.5)

    for c in cues:
        t, kind, v = c["t"], c["kind"], c.get("v", 1.0)
        pan = float(rng.uniform(-0.3, 0.3))
        if kind == "key":
            m.add(t, s_key(v, bool(c.get("soft"))), 0.16, pan=pan * 0.5, verb=0.04)
        elif kind == "mark":
            m.add(t, band(int(0.5 * SR), 800, 3000) * env(0.5, 0.18, 0.12), 0.05, verb=0.1)
        elif kind == "tick":
            m.add(t, s_tick(v), 0.11, pan=pan, verb=0.15)
        elif kind == "whoosh":
            m.add(t - 0.3, s_whoosh(v), 0.3, pan=-0.2, verb=0.25)
        elif kind == "riser":
            m.add(t, s_riser(c.get("d", 1.0)), 0.18, verb=0.2)
        elif kind == "thud":
            m.add(t, s_sub(120, 50, 0.8, 0.18), 0.5 * v, verb=0.1)
        elif kind == "impact":
            m.add(t, s_impact(v, c.get("tone", 0)), 0.62, verb=0.35)
        elif kind in ("allow", "deny", "hold"):
            m.add(t, s_verdict(kind, v), 0.42, pan=pan, verb=0.2)
        elif kind == "tone":
            d = c.get("d", 1.0)
            m.add(t, warm(c.get("f", 220), d) * env(d, 0.3, 0.5), 0.1, verb=0.3)
        elif kind == "glint":
            m.add(t, s_glint(), 0.35, pan=0.3, verb=0.4)
        elif kind == "chord":
            pass  # carried by the pad placed above
        elif kind == "swell":
            d = c.get("d", 1.5)
            m.add(t, band(int(d * SR), 200, 2000) * (t_axis(d) / d) ** 2 * np.minimum(1, (d - t_axis(d)) / 0.1), 0.06, verb=0.3)
        elif kind == "resolve":
            m.add(t, s_resolve(), 0.6, verb=0.35)
        elif kind == "shimmer":
            m.add(t, s_shimmer(c.get("d", 1.2)), 0.5, verb=0.45)
        elif kind == "final":
            m.add(t, s_impact(0.9, 2), 0.55, verb=0.5)

    # reverb: a decorrelated exponential tail, convolved in the frequency domain
    n_ir = int(2.4 * SR)
    t_ir = t_axis(2.4)
    decay = np.exp(-t_ir / 0.55)
    irs = [band(n_ir, 200, 6000) * decay for _ in range(2)]
    L, R = m.L.copy(), m.R.copy()
    size = 1 << int(np.ceil(np.log2(len(m.verb) + n_ir)))
    V = np.fft.rfft(m.verb, size)
    for out, ir in ((L, irs[0]), (R, irs[1])):
        wet = np.fft.irfft(V * np.fft.rfft(ir, size), size)[: len(out)]
        out += 0.09 * wet
    n_end = int((end + 0.05) * SR)
    L, R = L[:n_end], R[:n_end]
    fade = int(0.5 * SR)
    for x in (L, R):
        x[-fade:] *= np.linspace(1, 0, fade) ** 2
    peak = max(np.abs(L).max(), np.abs(R).max())
    L, R = np.tanh(1.2 * L / peak) / np.tanh(1.2), np.tanh(1.2 * R / peak) / np.tanh(1.2)
    return L, R


def main() -> None:
    cues_path, out_path = Path(sys.argv[1]), Path(sys.argv[2])
    spec = json.loads(cues_path.read_text())
    L, R = build(spec["cues"], spec["end"])
    raw = out_path.with_suffix(".raw.wav")
    pcm = (np.stack([L, R], axis=1) * 0.89 * 32767).astype(np.int16)
    with wave.open(str(raw), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", str(SR), str(out_path)], check=True)
    print("wrote", out_path)


if __name__ == "__main__":
    main()
