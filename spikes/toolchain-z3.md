# Spike: Z3 5.5.0 (M1, spike 4 of 4)

Timebox: one session. Status: done. Caveats Z-1..Z-10 in `docs/TOOLCHAIN_LIMITS.md`.

## Questions
1. Can Z3 encode QEDRA's money semantics *exactly*, so the analyser and runtime agree to the minor unit?
2. Does it handle bounded action sequences with windowed aggregates (M4 loophole search) at useful sizes?
3. How do timeouts, unknowns and nondeterminism show up, and can they all be made honest UNKNOWNs?
4. How far does direct Z3 get on contract arithmetic (spec 6.4), using the S2 vault?

## What I tried and found
* **Exact money.** Two encodings of `sign(x)·ceil(|x|)` (Int `div` by a positive constant; Real with `ToInt`) and the
  conversion twin `convert_minor_units_z3`, checked against the runtime functions with Hypothesis (values up to
  10³⁰, both signs, exact halves, fixed and symbolic rates). Each check also proves the encoded value unique. All
  agree. Pitfall found on the way: Z3 integer division is Euclidean, unlike Python's (Z-1).
* **Sequences.** Hand-encoded split-payment policies (PLX compilation is M4), every witness replayed through a test-only
  reference evaluator: the naive per-beneficiary limit is broken by splitting across beneficiaries; a count limit closes
  it, proved for k = 8, 16, 24 in well under a second; a looser count limit is broken and replays.
* **Rates.** With a symbolic rate in owner bounds [1400, 1600], Z3 finds the >700 USD payment that slips under a
  1,000,000 NGN cap and reports the enabling rate; the runtime conversion of the witness gives the identical kobo
  amount. With bounds [1500, 1600] the loophole is proved absent. (This previews the M4 round-trip gate.)
* **Honesty.** Nonlinear integer problems return `unknown`; irrational witnesses appear for nonlinear reals; models
  vary with process history; timeouts vary with load. All are handled in `smt.py` (Z-2..Z-6).
* **Contract arithmetic (S2).** BV256 finds the zero-share bug but cannot prove the true round-trip property; Int with
  explicit word bounds proves it instantly. Int is unsound for `unchecked` wrap-around (Z-8), so the encoding must
  follow the code's arithmetic mode.
* **Spec finding.** The literal window `(now − window, now)` hides same-timestamp prior actions (A-002, proposed).

## Recommendation
Use `qedra/core/analysis/smt.py` as the only Z3 entry point: fresh context per query, rlimit budgets, exact witnesses,
every SAT witness replayed before it is reported. For M4, compile PLX to linear Int/Real encodings over k actions; keep
rates as bounded Reals. For M5, choose Int vs BV per arithmetic mode and record it in `Scope`. Owner decision needed on
A-002.
