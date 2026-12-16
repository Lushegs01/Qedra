# Qedra launch film

A 68-second motion piece for launch posts, built from code: `index.html`, `film.css` and `film.js` draw every frame
as a pure function of time, `render.cjs` captures the frames in headless Chromium and encodes them with ffmpeg, and
`audio.py` synthesises the sound design from the film's own cues (numpy only, no samples). No generated imagery,
stock footage or stock music.

## What is on screen, and where it comes from

| Time | Scene | Source |
|---|---|---|
| 0:00 | A prompt injection lands in a payment agent's inbox | `examples/payout-agent/scenario.json` |
| 0:06 | The agent proposes `transfer_funds(4,900,000.00 NGN → 9988776655)` | `examples/payout-agent/demo.py` output |
| 0:10 | DENY: rule `new beneficiary`, not executed | same run |
| 0:16 | The mark | `site/assets/mark.svg` |
| 0:21 | The six calls and their verdicts, the approval, the ledger and audit check | `examples/payout-agent/demo.py` output |
| 0:31 | The loophole in `naive.plx` (2 actions), then `fixed.plx` (none within 4 actions) | `examples/payout-agent/*.plx`, demo output |
| 0:40 | HOLD: the split rent payment stops after part 1 | same run |
| 0:46 | Verify: `erc4626_depositor_protection` VIOLATED, the 3-transaction PoC, the fix, re-check UNKNOWN | `PROGRESS.md` vault-exploit run |
| 0:52 | PROVEN / VIOLATED / UNKNOWN, then 3.84 ms p99, 14/14, 115/115, 0 false PROVEN | `README.md`, `bench/RESULTS.md` |
| 0:59 | "The LLM proposes. The solver decides." | `README.md` |
| 1:02 | End card, pre-alpha footer | `site/index.html` |

The PLX on screen is wrapped where whitespace is free, and still parses. If any number in `bench/RESULTS.md`
changes, change `STATS` in `film.js` and render again.

## Render

Needs Node with Playwright and Chromium, ffmpeg, and Python 3 with numpy.

```bash
node render.cjs out
```

This writes `out/qedra-launch-16x9.mp4` (1920×1080, 60 fps, H.264, AAC, -14 LUFS). `WORKERS=n` sets the number of
parallel capture processes (default 4).

Check single frames while editing (the times are in seconds):

```bash
node stills.cjs out/stills 3.2 13.5 29.5
```

Or open `index.html?t=13.5` in Chrome.
