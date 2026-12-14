# QEDRA — *The Age of Autonomous AI* (75 s flagship film)

**Autonomous agents. Verifiable security.** Every frame of this film is drawn by code in this folder, from one
timeline (`src/timeline.json`), so picture, narration, captions, music and effects stay in sync in every version.

```bash
film/build.sh                                  # all deliverables into film/out/deliver/
```

```bash
URL=https://<verified-site> film/build.sh       # end card with the real URL instead of the placeholder
```

Requirements: Node 22, ffmpeg, Python with `numpy` and `scipy` (`PY=/path/to/python`). `npm install` in `film/` once.
A full build takes about 40 minutes on 4 cores.

## Deliverables (`film/out/deliver/`)

| # | File | Notes |
|---|---|---|
| 1 | `QEDRA_TheAgeOfAutonomousAI_75s_4K_master_clean.mp4` | 3840×2160, 24 fps, H.264 + AAC 320k, −14 LUFS, −1 dBTP |
| 2 | `QEDRA_30s_X_1080p_captioned.mp4` | Problem → reveal → live DENY → brand |
| 3 | `QEDRA_15s_teaser_1080p.mp4` | Opening → DENY moment (music only) → brand |
| 4 | `QEDRA_42s_vertical_1080x1920_captioned.mp4` | Re-laid-out for 9:16, not cropped |
| 5 | `QEDRA_website_hero_loop_1080p_silent.mp4` + poster | Textless environment loop |
| 6 | master clean | = #1 (no subtitles) |
| 7 | `QEDRA_TheAgeOfAutonomousAI_75s_4K_master_captioned.mp4` | Captions burned in, headlines lifted to make room; also `QEDRA_captions_en.srt` |
| 8 | `QEDRA_thumbnail_*.png/jpg` | 4K reveal, 4K DENY moment, end card, 1280×720 |
| 9 | `QEDRA_75s_voiceover_master_48k.wav` | Narration alone, on the film's timeline |
| 10 | `QEDRA_75s_music_and_effects_master_48k.wav` | Score and sound design alone |

## Where every product claim comes from

Nothing shown as product output was invented. The values on screen are read from files produced by the real code:

- **Scenes 3, 5, 6, 7 (DENY, proof, ALLOW, Anvil receipt)**: `capture/onchain.json`, written by
  `capture/onchain_payout.py`. That script runs the shipped treasury demo's contracts and **unchanged** policy
  (`examples/treasury-agent/treasury.plx`) through the real `ChainGuard` and `GuardedSigner` on two local anvil nodes:
  - an injected instruction makes the scripted agent propose `treasury.pay(USDC, 0xa0ee…79720, 250,000 USDC)`;
    Guard simulates it on a fork, the solvency invariant goes `true → FALSE`, rule **"breaks solvency"** denies it,
    decided in **66 ms** (fork simulation 59 ms); nothing is signed. Re-reading the chain afterwards: treasury still
    1,000,000 USDC, the unknown address 0 USDC, agent nonce 0, block 12;
  - a supplier invoice makes it propose 25,000 USDC; Guard **ALLOW** in 49 ms; the guarded signer sends
    `0x22037ebe…6e91`, receipt status 1, block 13, gas 57,578; treasury 975,000 USDC, still solvent; audit hash chain
    verifies.
  The terminal in the film shows that run's stdout lines verbatim (typeset in the film's mono face, paced for reading).
  The latencies are one measured run on this build machine, not a benchmark.
- **Scene 8 (formal analysis)**: real screenshots of the running QEDRA dashboard (`assets/ui/`), Policy editor →
  *Analyse* on the shipped `examples/payout-agent/naive.plx`. The Z3 loophole search returned a 2-action witness
  (0.01 NGN then 1,000,000 NGN to the same beneficiary, both ALLOW) and the dashboard reports it replayed through the
  runtime engine. The bar chart beside it redraws exactly that witness. On screen and in the narration, analysis is
  presented as running on the policy before deployment, not on each runtime decision. Reproduce the dashboard with
  `capture/stack.sh <workdir>` (local throwaway tokens).
- **The mark** is the supplied `site/assets/mark.svg`, extruded. The wordmark is set in Inter Display; no new logo
  was made.

What the film deliberately does **not** show or claim: no customers, certifications, benchmarks, integrations or
guarantees; no LLM on the decision path (the agent in the demo is scripted, as in the repository's own demos);
Anvil is labelled as a local simulation throughout.

## Story and timing (75.0 s, 24 fps)

| Scene | Time | Picture | On-screen |
|---|---|---|---|
| 01 Emergence | 0:00–0:07 | Black, a pulse, an architecture of monoliths; the agent core assembles; slow dolly | INTELLIGENCE IS BECOMING AUTONOMOUS. |
| 02 Attack surface | 0:07–0:15 | Lateral track; pathways to PAYMENTS / TOOLS / SYSTEMS (solid, dashed, double); boundaries settle | MORE AUTONOMY. MORE RESPONSIBILITY. |
| 03 The problem | 0:15–0:23 | Macro follow of the proposed action (real values), decelerating toward execution; music drops | PROPOSING AN ACTION IS NOT AUTHORIZING IT. |
| 04 Reveal | 0:23–0:30 | The QEDRA mark rises as a monolith between agent and execution; the action is intercepted at its channel | QEDRA · AUTONOMOUS AGENTS. VERIFIABLE SECURITY. |
| 05 Live demo | 0:30–0:43 | Real Guard run, active policy scanned, DENY with rule and latency | REQUEST RECEIVED. POLICY EVALUATION. DECISION: DENY. |
| 06 Proof | 0:43–0:51 | Chain state before/after, read from anvil | BLOCKED BEFORE EXECUTION. |
| 07 Controlled autonomy | 0:51–1:01 | Second payout ALLOW, signed, mined; it passes through the channel to execution | DECISION: ALLOW. TRANSACTION CONFIRMED. · LOCAL ANVIL SIMULATION |
| 08 Formal analysis | 1:01–1:08 | Dashboard policy editor, Z3 loophole witness | DETERMINISTIC ENFORCEMENT. FORMAL POLICY ANALYSIS. VERIFIABLE DECISIONS. |
| 09 Brand | 1:08–1:15 | Cut to black, one impact, the mark, light along its edge | QEDRA · tagline · EXPERIENCE THE LIVE SECURITY DEMO. · URL |

Colour: #050505 / #080D18 grounds, #3689F5 light, #F4F6FA type, #8B95A7 secondary; red #EF5350 and green #36B77B
appear only for DENY and ALLOW states. Type: Inter Display, JetBrains Mono for identifiers, policies and logs.

## Sound

- **Narration**: ElevenLabs, voice "Cliff – Warm, Authoritative Narrator", model eleven_v4, one take per line,
  placed by `timeline.json`; word timings drive the captions.
- **Score and effects**: `audio/score.py`, synthesised from scratch (no samples, no stock): a D-minor drone and pads,
  plucked arpeggios and soft drums for the rising activity, a heartbeat-and-shimmer tension bed, the QEDRA signature
  (reversed swell → D5·A5·E6 FM bell over a sub hit), a falling-semitone DENY, a rising-fifth ALLOW, processing ticks,
  and a final impact with a controlled sub-bass decay into silence. Music is ducked under the voice.

## Open items before publishing

1. **Website URL**: the end card says `[INSERT VERIFIED WEBSITE URL]`. Rebuild with `URL=...`.
2. **Narrator voice**: chosen from the ElevenLabs library; swap the voice id and regenerate `assets/vo/*.mp3` (same
   file names) if the brand prefers another. Check the voice's licence terms for paid media.
3. Pre-alpha status: the repository says Qedra is not ready to protect real funds; the film makes no such claim, but
   any accompanying copy should stay consistent with `README.md`.
