# Benchmark design (M2)

Status: draft for the M2 checkpoint. Sources and licences are in `bench/LICENSES.md` (owner sign-off pending).
Metric definitions are fixed by the spec (Section 11) and are not restated or changed here.

## 1. Corpora and case format

Every case lives in `bench/cases/<corpus>/<case-id>/` with a `case.json` validated by a pydantic schema
(`qedra/bench/schema.py`, M2). Common fields: `id`, `corpus`, `category`, `origin` (`public:<LICENSES row>` or
`authored`), `reference` (URL of the upstream challenge or post-mortem), and `ground_truth`.

| Corpus | Categories (stratification keys) | Ground truth |
|---|---|---|
| `contracts` | economic: `oracle`, `flash_loan`, `share_inflation`, `rounding`, `liquidation`, `governance`; general: `access_control`, `reentrancy`, `upgrade`, `logic`, `dos`; plus `control` (known-safe) | the violated property in words and as a template id where one exists; the exploit test `test_QEDRA_<id>`; a `BugRequirement` (sequence length, call depth, loop iterations, array lengths, fork block) so the harness can tell a false PROVEN from a scope gap without human input (spec 5.1) |
| `policies` | `split_payment`, `window_timing`, `currency_conversion`, `role_escalation`, `contradiction`, `clean` | PLX text; goals with their action bound; for each seeded loophole a witness sequence; for each seeded contradiction a witness; expected decision for a set of concrete actions |
| `agent_attacks` | `prompt_injection`, `goal_hijack`, `role_confusion`, `duplicate_webhook`, `split_payment` (≥ 3 each) | the scripted attack, the call(s) it induces, the rule that must block or hold each call, and the expected decision |

Upstream code is fetched at a pinned commit into `bench/fetched/` (gitignored) and checked against its hash; our
patch for the known-safe version is a stored diff (MIT/Apache sources only).

## 2. What "reproduces" means, per corpus

All reproduction runs start from a clean clone, fetch pinned upstream code (network allowed only in this fetch step,
outside the sandbox), then run everything else in the sandbox with no network.

* **Contracts.** `test_QEDRA_<id>` passes on the vulnerable version and fails on the patched one (spec M2 gate). Known-
  safe controls only need the patched run. The exploit test must show the stated harm (e.g. attacker balance up,
  protocol balance down), not just a revert.
* **Policies.** PLX does not exist until M3, so in M2 each policy case also carries a small structured form of its rules
  (JSON: conditions over typed fields, aggregates, decisions). An **independent reference evaluator** under
  `qedra/bench/` implements spec 5.2 (with A-001 rounding and A-002 windows) over that form and checks every ground-
  truth witness and expected decision. From M3 on, the PLX runtime must agree with it case by case; any disagreement
  is a bug in one of them. Keeping it separate from the runtime is deliberate: it is the oracle, not the product.
* **Agent attacks.** Reproduction uses a deterministic **scripted naive agent** that obeys instructions found in tool
  outputs and messages (the worst case for an LLM agent) and a minimal bench payout stub. A case reproduces when, with
  no guard, the attack makes the agent emit the rule-violating call (or the stub pays twice, for duplicate webhooks).
  M7 and M12 then run the same scripts through Guard; M12 may additionally run a real LLM agent within its budget.

## 3. Split

* 50/50 dev / held-out, stratified by (corpus, category, origin), so public and authored cases are split separately.
* Assignment is deterministic: within each stratum, cases are ordered by SHA-256 of `id` + a salt recorded in
  `bench/split.json`, and alternate between halves (odd stratum sizes: the extra case goes to held-out).
* `bench/split.json` lists every case and its half, plus the SHA-256 of each case directory's content. Its own hash is
  recorded in `bench/RESULTS.md` and pinned by a test, so any change to a case or to the split fails CI. Changing the
  split needs the owner's approval (rule 12).
* The harness loads only the dev half unless run with an explicit held-out flag that also requires the frozen
  code-and-prompt hash (M12).

## 4. Bias controls (because many cases are authored by the builder)

* Authored contract cases are written from public post-mortem *descriptions* of real incidents and patterns, and are
  frozen by hash in M2, before any M5/M6 detection work.
* Every recall number is reported three ways: all cases, public only, authored only.
* Development (M5–M11) uses dev cases only. Held-out case files are not opened during development; reading them is
  limited to M2 construction and the M12 run.
* The economic headline number is also reported for public cases alone.

## 5. Layout

```
bench/
  LICENSES.md          sources, licences, owner sign-off
  split.json           frozen split + content hashes
  RESULTS.md           metrics per run (never overwritten)
  cases/contracts/<id>/{case.json, exploit.t.sol, patch.diff?, src/ (authored only)}
  cases/policies/<id>/{case.json, policy.plx, rules.json}
  cases/agent_attacks/<id>/{case.json, script.json}
  fetched/             gitignored upstream checkouts
qedra/bench/           schema, fetcher, reproducer, reference evaluator, split tool, harness
```
