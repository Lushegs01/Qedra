"""Sound for the Qedra flagship film: synthesised from scratch (numpy only), synced to the film, with the narration.

usage: python3 audio.py timeline.json sound.wav [--no-vo]

timeline.json (written by render.cjs from window.FILM) holds the cues (keystrokes, verdicts, wipes, impacts), the
music regions (tension, pulse, peak, outro), the narration placements and the folder of narration wavs (prep_vo.py).
Three buses: narration on top; music ducked hard under it; effects ducked lightly. The mix is loudness-normalised to
-14 LUFS with ffmpeg, true peak -1.5 dB.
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


# ---- V2 additions to the palette -------------------------------------------------------------------------------
def blip(m: float, d: float = 0.18, decay: float = 0.05, bright: float = 0.25) -> np.ndarray:
    return (sine(note(m), d) + bright * sine(note(m) * 2.003, d)) * env(d, 0.002, decay)


def seq(parts: list[tuple[float, np.ndarray]], d: float) -> np.ndarray:
    x = np.zeros(int(d * SR))
    for t, p in parts:
        i = int(t * SR)
        j = min(len(x), i + len(p))
        x[i:j] += p[: j - i]
    return x


def s_signature() -> np.ndarray:
    """Qedra's motif: A, E, B rising a fifth each time, bell-like, over a soft low A. Used at the reveal and the end."""
    bell = lambda m: (sine(note(m), 2.4) + 0.35 * sine(note(m) * 2.76, 2.4) * env(2.4, 0.001, 0.25) + 0.2 * sine(note(m) * 4.07, 2.4) * env(2.4, 0.001, 0.08)) * env(2.4, 0.002, 0.9)
    x = seq([(0.0, bell(69) * 0.5), (0.16, bell(76) * 0.42), (0.32, bell(83) * 0.36)], 3.0)
    x += seq([(0.0, warm(note(45), 2.6, 0.002) * env(2.6, 0.05, 1.0) * 0.5)], 3.0)
    return x


def s_notify() -> np.ndarray:
    return seq([(0, blip(88, 0.2, 0.05)), (0.09, blip(95, 0.3, 0.08))], 0.5) * 0.5


def s_initiate() -> np.ndarray:
    d = 0.35
    t = t_axis(d)
    return (sine(500 + 900 * (t / d), d) * env(d, 0.003, 0.08) + 0.3 * band(len(t), 2000, 6000) * env(d, 0.001, 0.01)) * 0.5


def s_reject() -> np.ndarray:
    d = 0.5
    x = sum(sine(f, d) / k for k, f in ((1, 185), (2, 196), (3, 370)))
    return x * env(d, 0.003, 0.14) * (0.7 + 0.3 * np.sign(np.sin(2 * np.pi * 22 * t_axis(d)))) * 0.45


def s_warn() -> np.ndarray:
    d = 1.0
    return (warm(note(64), d, 0.002) + 0.8 * warm(note(65), d, 0.002)) * env(d, 0.01, 0.3) * 0.5


def s_click() -> np.ndarray:
    d = 0.08
    return band(int(d * SR), 1200, 4500) * env(d, 0.0005, 0.008) + 0.5 * sine(1100, d) * env(d, 0.0005, 0.015)


def s_confirm() -> np.ndarray:
    return seq([(0, blip(81, 0.7, 0.2)), (0.07, blip(85, 0.7, 0.2)), (0.14, blip(88, 0.9, 0.3)), (0.0, s_sub(110, 55, 0.6, 0.12) * 0.6)], 1.2) * 0.6


def s_metric(i: int) -> np.ndarray:
    m = (76, 79, 81, 84)[i % 4]
    return seq([(0, blip(m, 0.9, 0.22, 0.4)), (0, 0.4 * blip(m + 12, 0.6, 0.1))], 0.9) * 0.5


def s_line(n: int) -> np.ndarray:
    return seq([(0, s_sub(130, 55, 0.9, 0.2) * 0.5), (0, blip(69 if n == 1 else 76, 1.0, 0.3, 0.1) * 0.25)], 1.0)


def s_focus() -> np.ndarray:
    d = 0.5
    return seq([(0, band(int(d * SR), 3000, 9000) * env(d, 0.12, 0.08) * 0.25), (0, blip(93, 0.3, 0.06) * 0.2)], d)


# ---- arrangement ----------------------------------------------------------------------------------------------
def build(spec: dict, with_vo: bool) -> tuple[np.ndarray, np.ndarray]:
    end = spec["end"]
    n = int((end + 3) * SR)
    music, sfx = Mix(end + 3), Mix(end + 3)
    vo = np.zeros(n)

    if with_vo:
        vdir = Path(spec["vodir"])
        for p in spec["vo"]:
            f = vdir / f"vo_{p['id']}.wav"
            if not f.exists():
                print("narration missing:", f.name)
                continue
            with wave.open(str(f)) as w:
                x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float64) / 32768
            x *= 0.25 / (np.sqrt(np.mean(x[np.abs(x) > 0.02] ** 2)) + 1e-9)  # level every take alike
            i = int(p["t"] * SR)
            j = min(n, i + len(x))
            vo[i:j] += x[: j - i]

    for b in spec["bed"]:
        a, z, kind, g = b["a"], b["b"], b["kind"], b.get("gain", 1.0)
        d = z - a
        if d <= 0.05:
            continue
        t = t_axis(d + 1.0)
        out_env = np.minimum(1, np.maximum(0, (d + 1.0 - t) / 1.0))
        if kind == "tension":
            x = (0.6 * sine(55, d + 1) + 0.3 * sine(82.41, d + 1) + 0.15 * sine(110.3, d + 1)) * (0.65 + 0.35 * np.sin(2 * np.pi * 0.21 * t))
            x *= np.minimum(1, t / 1.2) * (1 + 0.9 * (np.minimum(t, d) / d) ** 3)
            x += 0.08 * band(len(t), 150, 700) * np.minimum(1, t / 2)
            music.add(a, x * out_env, 0.11 * g, verb=0.05)
        elif kind == "pulse":
            beat = 0.8
            k = 0
            while k * beat < d:
                tb = a + k * beat
                music.add(tb, s_kick(), 0.2 * g, verb=0.03)
                for h in (1, 2, 3):
                    music.add(tb + h * beat / 4, s_hat(0.6 if h == 2 else 0.3), 0.12 * g, pan=0.25 if h % 2 else -0.25, verb=0.02)
                k += 1
            prog = [(45, 57, 60, 64), (41, 57, 60, 65), (48, 55, 60, 64), (43, 55, 59, 62)]
            i = 0
            while i * 6.4 < d:
                dd = min(6.4 + 0.8, d - i * 6.4 + 0.8)
                music.add(a + i * 6.4, s_pad(prog[i % 4], dd, 1.2, 0.8), 0.09 * g, verb=0.35)
                i += 1
        elif kind == "peak":
            x = s_pad((45, 52, 57, 60, 64, 71), d + 1.0, 0.4, 1.0)
            music.add(a, x * (0.7 + 0.6 * np.minimum(1, t / d)), 0.14 * g, verb=0.5)
        elif kind == "outro":
            music.add(a, s_pad((45, 52, 57, 61, 64, 71), d + 0.5, 1.2, 1.6), 0.12 * g, verb=0.5)

    for c in spec["cues"]:
        t, kind, v = c["t"], c["kind"], c.get("v", 1.0)
        pan = float(rng.uniform(-0.3, 0.3))
        if kind == "key":
            sfx.add(t, s_key(v, bool(c.get("soft"))), 0.13, pan=pan * 0.5, verb=0.04)
        elif kind == "notify":
            sfx.add(t, s_notify(), 0.5, verb=0.3)
        elif kind == "initiate":
            sfx.add(t, s_initiate(), 0.45, verb=0.2)
        elif kind == "tick":
            sfx.add(t, s_tick(v), 0.11, pan=pan, verb=0.15)
        elif kind == "whoosh":
            sfx.add(t - 0.3, s_whoosh(v), 0.26, pan=-0.2, verb=0.25)
        elif kind == "riser":
            sfx.add(t, s_riser(c.get("d", 1.0)), 0.16, verb=0.2)
        elif kind == "thud":
            sfx.add(t, s_sub(120, 50, 0.8, 0.18), 0.45 * v, verb=0.1)
        elif kind == "impact":
            sfx.add(t, s_impact(v, 0), 0.62, verb=0.35)
        elif kind == "reject":
            sfx.add(t, s_reject(), 0.5, verb=0.2)
        elif kind == "holdhit":
            sfx.add(t, s_impact(0.6, 1), 0.5, verb=0.35)
        elif kind in ("allow", "deny", "hold"):
            sfx.add(t, s_verdict(kind, v), 0.36, pan=pan, verb=0.2)
        elif kind == "fail":
            sfx.add(t, s_verdict("deny", 1.0), 0.45, verb=0.2)
        elif kind == "confirm":
            sfx.add(t, s_confirm(), 0.6, verb=0.35)
        elif kind == "tone":
            d = c.get("d", 1.0)
            sfx.add(t, warm(c.get("f", 220), d) * env(d, 0.3, 0.5), 0.1, verb=0.3)
        elif kind == "glint":
            sfx.add(t, s_glint(), 0.3, pan=0.3, verb=0.4)
        elif kind == "signature":
            sfx.add(t, s_signature(), 0.3, verb=0.5)
        elif kind == "focus":
            sfx.add(t, s_focus(), 0.5, verb=0.2)
        elif kind == "warn":
            sfx.add(t, s_warn(), 0.3, verb=0.3)
        elif kind == "click":
            sfx.add(t, s_click(), 0.4, pan=pan, verb=0.1)
        elif kind == "metric":
            sfx.add(t, s_metric(c.get("i", 0)), 0.4, verb=0.3)
        elif kind == "line":
            sfx.add(t, s_line(c.get("n", 1)), 0.5, verb=0.3)
        elif kind == "peak":
            sfx.add(t, s_impact(0.8, 2), 0.45, verb=0.5)
        elif kind == "swell":
            d = c.get("d", 1.5)
            sfx.add(t, band(int(d * SR), 200, 2000) * (t_axis(d) / d) ** 2 * np.minimum(1, (d - t_axis(d)) / 0.1), 0.05, verb=0.3)
        elif kind == "resolve":
            sfx.add(t, s_resolve(), 0.5, verb=0.35)
        elif kind == "shimmer":
            sfx.add(t, s_shimmer(c.get("d", 1.2)), 0.4, verb=0.45)
        elif kind == "final":
            sfx.add(t, s_signature(), 0.4, verb=0.5)
            sfx.add(t, s_impact(0.5, 2), 0.3, verb=0.5)

    # reverb per bus, then ducking: a smoothed narration envelope (fast attack, slow release)
    def verb(m: Mix) -> tuple[np.ndarray, np.ndarray]:
        n_ir = int(2.4 * SR)
        decay = np.exp(-t_axis(2.4) / 0.55)
        L, R = m.L.copy(), m.R.copy()
        size = 1 << int(np.ceil(np.log2(len(m.verb) + n_ir)))
        Vf = np.fft.rfft(m.verb, size)
        for out in (L, R):
            wet = np.fft.irfft(Vf * np.fft.rfft(band(n_ir, 200, 6000) * decay, size), size)[: len(out)]
            out += 0.09 * wet
        return L[:n], R[:n]

    mL, mR = verb(music)
    sL, sR = verb(sfx)
    hop = 480
    rms = np.sqrt(np.convolve(vo[: len(vo) // hop * hop].reshape(-1, hop).__pow__(2).mean(1), np.ones(3) / 3, "same"))
    on = np.clip(rms / 0.08, 0, 1)
    sm = np.zeros_like(on)
    for i in range(len(on)):  # attack ~30 ms, release ~400 ms
        prev = sm[i - 1] if i else 0.0
        sm[i] = prev + (on[i] - prev) * (0.5 if on[i] > prev else 0.025)
    duck = np.interp(np.arange(n), np.arange(len(sm)) * hop, sm)
    gm, gs = 1.9 * (1 - 0.62 * duck), 1 - 0.35 * duck
    if "--levels" in sys.argv:  # narration vs the ducked music and effects, per line
        db = lambda x: 20 * np.log10(np.sqrt(np.mean(x**2)) + 1e-9)
        for p in spec["vo"]:
            i, j = int(p["t"] * SR), int((p["t"] + p["dur"]) * SR)
            print(f"{p['id']:>4}  vo {db(vo[i:j]):6.1f}  music {db(mL[i:j] * gm[i:j]):6.1f}  fx {db(sL[i:j] * gs[i:j]):6.1f}")
    L = mL * gm + sL * gs + vo
    R = mR * gm + sR * gs + vo
    n_end = int((end + 0.05) * SR)
    L, R = L[:n_end], R[:n_end]
    fade = int(0.6 * SR)
    for x in (L, R):
        x[-fade:] *= np.linspace(1, 0, fade) ** 2
    peak = max(np.abs(L).max(), np.abs(R).max())
    L, R = np.tanh(1.1 * L / peak) / np.tanh(1.1), np.tanh(1.1 * R / peak) / np.tanh(1.1)
    return L, R


def main() -> None:
    spec_path, out_path = Path(sys.argv[1]), Path(sys.argv[2])
    spec = json.loads(spec_path.read_text())
    L, R = build(spec, "--no-vo" not in sys.argv)
    raw = out_path.with_suffix(".raw.wav")
    pcm = (np.stack([L, R], axis=1) * 0.89 * 32767).astype(np.int16)
    with wave.open(str(raw), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", str(SR), str(out_path)], check=True)
    raw.unlink()
    print("wrote", out_path)


if __name__ == "__main__":
    main()
