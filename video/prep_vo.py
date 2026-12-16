"""Prepare the narration: speed, clean-up, splits at word boundaries, and the timing file the film reads.

usage: python3 prep_vo.py <out dir>

Reads vo/*.mp3 (ElevenLabs takes) and vo/words.json (their word timestamps). Writes, for each piece in PIECES,
<out>/vo_<id>.wav (48 kHz mono, sped up by TEMPO with pitch kept, high-passed and gently compressed), and
vo/lines.js (window.VO = {id: {dur, text, words}}) so the film can sync to words. A line whose take is missing
is written with its estimated length and no audio, so the film can be laid out before it is generated.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPO = 1.12
# id: (take file, first word index, last word index (inclusive) or None, on-screen text, estimate for missing takes)
LINES = {
    "01": ("01a", "An AI agent receives an instruction. It looks legitimate. It sounds urgent."),
    "02": ("02a", "But an instruction is not authorization."),
    "03": ("03a", "Before the action executes, Qedra evaluates the decision. If it violates the enforced policy, it is denied."),
    "04": ("04a", "Meet Qedra. Security infrastructure for autonomous execution."),
    "05": ("05a", "Every consequential action is evaluated against explicit security constraints before execution."),
    "06": ("06b", "Because a policy can appear correct and still contain exploitable gaps. Qedra examines the constraints, exposes violations, and provides evidence for its decisions."),
    "07": ("07a", "And when an action cannot be allowed on its own, it is held for human review."),
    "08": ("08a", "The same commitment to evidence extends to smart contracts: expose the exploit, reproduce the failure, and test the fix."),
    "09": ("09a", "Measured, not promised. From low-latency guard decisions to reproducible policy and contract verification results."),
    "10": ("10a", "The LLM proposes. The solver decides."),
    "11": ("11a", "Trust execution to verification. Build with Qedra."),
}
# Pieces are what the film places: a whole line, or a run of its words. (line, first word, last word or None)
PIECES = {
    "01": ("01", 0, None), "02": ("02", 0, None),
    "03a": ("03", 0, 7), "03b": ("03", 8, None),  # "...evaluates the decision." | "If it violates ..."
    "04": ("04", 0, None), "05": ("05", 0, None), "06": ("06", 0, None), "07": ("07", 0, None),
    "08": ("08", 0, None), "09": ("09", 0, None), "09a": ("09", 0, 2),  # "Measured, not promised."
    "10": ("10", 0, None), "11": ("11", 0, None),
}
WPS_EST = 2.0 * TEMPO  # the narrator's measured pace, for lines not generated yet


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    takes = json.loads((HERE / "vo" / "words.json").read_text())
    shown = {}
    for pid, (lid, a, b) in PIECES.items():
        take, text = LINES[lid]
        words_txt = text.split()
        words_txt = words_txt[a : (b + 1 if b is not None else None)]
        mp3 = HERE / "vo" / f"{take}.mp3"
        if take not in takes or not mp3.exists():
            dur = round(len(words_txt) / WPS_EST + 0.2, 2)
            shown[pid] = {"dur": dur, "text": " ".join(words_txt), "words": [], "missing": True}
            print(f"{pid}: missing take {take}, estimated {dur} s")
            continue
        ws = []
        for w in (w for w in takes[take]["words"] if w.get("type", "word") == "word"):
            # the script spells initialisms out ("L L M") so they are said right; merge them back into one word
            if ws and len(w["text"].strip(".,")) == 1 and w["text"][0].isupper() and len(ws[-1]["text"].strip(".,")) <= 3 and ws[-1]["text"].isupper():
                ws[-1] = {**ws[-1], "text": ws[-1]["text"] + w["text"], "end": w["end"]}
            else:
                ws.append(dict(w))
        assert len(ws) == len(text.split()), f"{take}: {len(ws)} spoken words, {len(text.split())} in the text"
        ws = ws[a : (b + 1 if b is not None else None)]
        t0 = max(0.0, ws[0]["start"] - 0.04)
        t1 = ws[-1]["end"] + 0.12
        wav = out / f"vo_{pid}.wav"
        af = f"atrim={t0}:{t1},asetpts=PTS-STARTPTS,atempo={TEMPO},highpass=f=75,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120:makeup=2,afade=t=in:d=0.02,areverse,afade=t=in:d=0.06,areverse"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mp3), "-af", af, "-ac", "1", "-ar", "48000", str(wav)], check=True)
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(wav)], capture_output=True, text=True).stdout)
        words = [{"w": wt, "s": round((w["start"] - t0) / TEMPO, 3), "e": round((w["end"] - t0) / TEMPO, 3)} for wt, w in zip(words_txt, ws)]
        shown[pid] = {"dur": round(dur, 3), "text": " ".join(words_txt), "words": words}
        print(f"{pid}: {dur:.2f} s  {' '.join(words_txt)}")
    (HERE / "vo" / "lines.js").write_text("window.VO = " + json.dumps(shown, indent=1) + ";\n")


if __name__ == "__main__":
    main()
