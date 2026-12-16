"""Subtitles for the film from the narration's word timings: an .srt for the platforms and an .ass to burn in.

usage: python3 subs.py <name>.timeline.json <out base> h|v

Captions are short single lines, broken at punctuation, timed to the words as spoken. The TTS script spells the
name the way it is said ("Kedra"); captions spell it Qedra.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

FIX = {"Kedra": "Qedra", "Kedra.": "Qedra.", "Kedra,": "Qedra,"}


WEAK = {"a", "an", "and", "the", "to", "on", "of", "in", "for", "with", "its", "it", "is", "be", "can", "from"}


def chunks(words: list[dict], limit: int) -> list[tuple[float, float, str]]:
    """Single-line captions that break at punctuation, and never end on a small word when a break is forced."""
    out, cur = [], []
    for k, w in enumerate(words):
        cur.append(w)
        text = " ".join(x["w"] for x in cur)
        nxt = words[k + 1]["w"] if k + 1 < len(words) else ""
        stop = re.search(r"[.,:;?!]$", w["w"]) and len(text) >= 12
        if stop or not nxt:
            out.append(cur)
            cur = []
        elif len(text) + 1 + len(nxt) > limit:
            keep = len(cur)
            while keep > 2 and cur[keep - 1]["w"].lower() in WEAK:
                keep -= 1
            out.append(cur[:keep])
            cur = cur[keep:]
    return [(c[0]["s"], c[-1]["e"], " ".join(x["w"] for x in c)) for c in out]


def ts(t: float, srt: bool) -> str:
    t = max(0.0, t)
    h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",") if srt else f"{h}:{m:02d}:{s:05.2f}"


def main() -> None:
    tl = json.loads(Path(sys.argv[1]).read_text())
    base, fmt = Path(sys.argv[2]), sys.argv[3]
    limit = 40 if fmt == "h" else 26
    caps = []
    for p in tl["vo"]:
        words = [{**w, "w": FIX.get(w["w"], w["w"])} for w in p["words"]]
        if not words:
            continue
        for a, b, text in chunks(words, limit):
            caps.append([p["t"] + a, p["t"] + b, text])
    for i, c in enumerate(caps):  # hold each caption a little, but never into the next
        nxt = caps[i + 1][0] if i + 1 < len(caps) else c[1] + 1
        c[1] = min(c[1] + 0.35, nxt - 0.02)
    srt = "\n".join(f"{i + 1}\n{ts(a, True)} --> {ts(b, True)}\n{t}\n" for i, (a, b, t) in enumerate(caps))
    base.with_suffix(".srt").write_text(srt)
    W, H = (1920, 1080) if fmt == "h" else (1080, 1920)
    size, mv = (44, 64) if fmt == "h" else (50, 300)
    ass = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Inter,{size},&H00F2F5F5,&H00F2F5F5,&H26080808,&H26080808,-1,0,0,0,100,100,0,0,3,14,0,2,80,80,{mv},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" + "\n".join(f"Dialogue: 0,{ts(a, False)},{ts(b, False)},Cap,,0,0,0,,{t}" for a, b, t in caps) + "\n"
    base.with_suffix(".ass").write_text(ass)
    print(f"wrote {base}.srt and .ass ({len(caps)} captions)")


if __name__ == "__main__":
    main()
