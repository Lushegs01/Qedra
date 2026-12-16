# Qedra flagship film

An 80-second launch film, built from code. `index.html`, `film.css` and `film.js` draw every frame as a pure
function of time. `render.cjs` captures the frames in headless Chromium and encodes them with ffmpeg. `audio.py`
synthesises the music and sound design from the film's own cues (numpy only, no samples) and mixes in the narration.
There is no generated imagery, stock footage or stock music. Everything on screen is Qedra's own output.

## Narration

The narration is an ElevenLabs voice (Grayson, model `eleven_v4`). The takes are in `vo/*.mp3` and their word
timestamps in `vo/words.json`. The TTS script spells the name as it is said ("Kedra") and initialisms letter by
letter ("L L M"); the on-screen text and captions spell them normally.

`prep_vo.py` trims each take to its words, speeds it up 1.12× (pitch kept), high-passes and compresses it, and splits
some lines in two. It writes `vo_<id>.wav` files and `vo/lines.js`. Scene lengths in `film.js` follow those
durations, so replacing a take re-times the film.

```bash
python3 prep_vo.py out/vo
```

## What is on screen, and where it comes from

| Scene | What it shows | Source |
|---|---|---|
| Threat | A prompt injection in a payment agent's inbox | `examples/payout-agent/scenario.json` |
| The agent obeys | It proposes `transfer_funds(4,900,000.00 NGN → 9988776655)` | `examples/payout-agent/demo.py` output |
| DENY | Rule `new beneficiary`; not executed | same run |
| Mark | The logo | `site/assets/mark.svg` |
| Product | The six calls and their verdicts, the approval, "paid once" | `examples/payout-agent/demo.py` output |
| Policy | The loophole in `naive.plx` (2 actions, 1,000,000.01 NGN), then `fixed.plx`: none within 4 actions | `examples/payout-agent/*.plx`, demo output |
| HOLD | Split rent payment: part 1 paid, parts 2 and 3 held for `finance_lead` | same run |
| Contracts | `erc4626_depositor_protection` VIOLATED, the 3-transaction PoC, FAILS → PASSES, re-check UNKNOWN | `PROGRESS.md` vault-exploit run |
| Evidence | 3.84 ms p99, 14/14, 115/115, 0 false PROVEN; development benchmark | `bench/RESULTS.md` |
| Line | "The LLM proposes. The solver decides." | `README.md` |
| End | CTA, qedrahq.vercel.app, pre-alpha footer | `site/index.html` |

Accuracy decisions:
- HOLD comes from a deterministic `require_approval` rule, so the film says "cannot be allowed on its own", not
  "not proven safe".
- The vault fix is "tested", not "verified": its re-check is UNKNOWN.
- The metrics are labelled as a development benchmark.

The PLX on screen is wrapped where whitespace is free, and still parses. If a number in `bench/RESULTS.md` changes,
change `STATS` in `film.js` and render again.

## Render

Needs Node with Playwright and Chromium, ffmpeg with libass, Python 3 with numpy, and the Inter font installed.

```bash
python3 prep_vo.py out/vo
node render.cjs --dpr 2 --subs --out out
node render.cjs --dpr 2 --cut --subs --out out
node render.cjs --fmt v --subs --out out
```

| Flag | Effect |
|---|---|
| `--dpr 2` | 3840×2160 |
| `--cut` | The ~31-second cutdown (`FILM.CUT` in `film.js`) |
| `--fmt v` | 1080×1920, laid out for vertical rather than cropped |
| `--subs` | Also writes a copy with the narration burned in as captions |
| `--dry` | Writes only the timeline, sound and captions |

Every render also writes `.srt` and `.ass` captions. Video is 60 fps H.264 (High, yuv420p, BT.709); audio is AAC
320 kb/s at 48 kHz, -14 LUFS, true peak -1.5 dB. `WORKERS=n` sets the number of parallel capture processes
(default 4). `python3 audio.py <timeline.json> x.wav --levels` prints the narration level against the ducked music
and effects, per line.

Check single frames while editing (times in seconds; `FMT=v` for vertical, `DPR=2` for 4K):

```bash
node stills.cjs out/stills 3.2 13.5 29.5
```
