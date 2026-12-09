# Spec amendments

Changes to the master build prompt, approved by the owner (rule 12). The prompt text is not stored in this
repository; this file is the authoritative list of where the build deviates from, or corrects, its wording.

## A-001 — §5.2 currency-conversion rounding (approved 2026-12-09; see D-004, D-019, D-020, D-021)

**Replaces** "Rounding: convert exactly, then round **up** to the target currency's minor unit." with:

> Rounding: convert exactly, then round **away from zero** to the target currency's minor unit: the result is
> `sign(x) · ceil(|x|)` in integer minor units, so **any** non-zero remainder (not only an exact .5) moves the value
> away from zero. Rounding can only increase a value's magnitude, so any comparison it affects trips earlier,
> never later.

**Replaces** "…with the same round-up encoded as integer ceiling." in the Z3 paragraph with:

> …encoded as `sign(x) · ceil(|x|)` in integer minor units, matching the runtime's rule exactly.

Worked examples (NGN, 2 dp), pinned by `tests/unit/test_money.py`:

| exact | runtime / Z3 | `ceil(x)` (wrong) | half-away-from-zero (wrong) |
|---|---|---|---|
| −15.3217 | **−15.33** | −15.32 | −15.32 |
| −15.325 | **−15.33** | −15.32 | −15.33 |
| 15.3201 | **15.33** | 15.33 | 15.32 |

Note on wording: the owner's approval text also used the phrase "half-away-from-zero at the exact .5 boundary".
That rule (round to nearest) would give −15.32 for −15.3217, which contradicts the approved example (−15.33) and the
approved formula `sign(x)·ceil(|x|)`. The build implements the formula; the phrase is not used. **Owner confirmed
2026-12-09:** the formula and example are the intent (−1532.17 kobo → −1533 kobo = −15.33 NGN); the prose was wrong.

Related, also approved:
- Chained conversions round at each step; the accumulated magnitude inflation is intentional (D-020).
- The audit log stores the rounded amount as canonical and the exact rational only as a debug field (D-021).

## A-002 — §5.2 aggregate window: same-timestamp prior actions (PROPOSED, awaiting owner decision; see D-047)

**Current text:** "The window covers prior actions on the same tool or chain in the interval `(now − window, now)`.
**The current action is never included.**"

**Problem (found by Z3, M1 spike 4):** read literally, the interval is open at `now`, so an action decided *earlier*
but stamped with the *same* timestamp as the current one (same clock tick, or a coarse clock) falls outside the
window. Four same-tick transfers of 1,000,000 NGN then pass a correct "≤ 3,000,000 NGN per actor per 24h" rule.
Pinned by `tests/unit/test_smt_sequences.py::test_open_window_reading_has_same_timestamp_loophole`.

**Proposed replacement:**

> The window covers prior actions on the same tool or chain that were **decided before** the current action and
> whose decision time `t` satisfies `now − window < t ≤ now`. The current action itself is never included.

"Prior" is defined by decision order (which the runtime already serialises), not by timestamp, so equal timestamps
cannot hide an action. This is strictly more conservative (limits trip earlier, never later). Until the owner decides,
the analyser and runtime implement the proposed reading (D-047).
