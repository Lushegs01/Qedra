# DECISIONS

One line of reasoning per non-obvious choice. IDs are stable; superseded decisions are struck, not deleted.

| ID | Date | Decision | Reason |
|---|---|---|---|
| D-001 | 2026-12-09 | Python 3.12 pinned in `.python-version`; `requires-python >=3.12` | Prompt specifies 3.12+; 3.12 is the lowest supported, so CI tests the floor. |
| D-002 | 2026-12-09 | Dependencies resolved by `uv add` on 2026-12-09 (pydantic 2.14.4, typer 0.29.3, z3-solver 5.5.0.0, pytest 9.2.0, hypothesis 6.170.35, ruff 0.17.6, mypy 2.4.1); exact versions locked in `uv.lock` | Rule 8: take current versions from the index, not memory; the lockfile is the pin. |
| D-003 | 2026-12-09 | Money stores `minor: int` + `Asset(code, decimals, kind)`; assets with same code but different decimals/chain are different assets | Tokens such as USDC have 6 decimals on some chains and 18 on others; mixing them must be a type error. |
| D-004 | 2026-12-09 | "Round up" in conversion is implemented as **round magnitude up (away from zero)** | For positive amounts this is the spec's ceiling. For negative amounts (e.g. `balance_change`) ceiling toward +inf would *shrink* an outflow and let a `< -X` limit trip later; away-from-zero keeps the spec's intent that rounding only makes limits trip earlier. Confirm at M3 review. |
| D-005 | 2026-12-09 | Built-in asset registry covers NGN, KES, GHS, ZAR, EGP, MAD, TZS (2 dp), UGX, RWF, XOF, XAF, JPY (0 dp), BHD, KWD (3 dp), USD/EUR/GBP, USDC/USDT (6), DAI/ETH/WETH (18); others via `register_asset` | Exponents per ISO 4217; African currencies first because they are the target market. 0- and 3-decimal currencies are included so rounding tests cover them. |
| D-006 | 2026-12-09 | No `Decimal` context arithmetic anywhere on money paths: parsing via `Fraction`, formatting from digits, canonical decimals via integer arithmetic | A hypothesis test found that `Decimal.scaleb`/`normalize` round at the default 28-digit precision, silently altering amounts > 10^28 minor units (realistic for 18-decimal tokens) and merging distinct amounts in idempotency hashes. |
| D-007 | 2026-12-09 | Tool-call arguments are parsed with `parse_json_exact` (`parse_float=Decimal`); floats are rejected *before* pydantic validation | Pydantic lax mode silently coerces a float into a lossy `Decimal`; the check must run on raw input. |
| D-008 | 2026-12-09 | Base images are pinned by digest (`python:3.12-slim@sha256:5b5fe8…`) | Reproducible sandbox; also avoids repeated Docker Hub pulls (rate limit 429 hit during M0). |
| D-009 | 2026-12-09 | GitHub Actions pinned by commit SHA (checkout v7.0.1, setup-uv v10.4.2, resolved via `git ls-remote`) | Supply-chain hygiene for a security product. |
| D-010 | 2026-12-09 | Sandbox: `--network none` by default; the only alternative is a pre-verified `--internal` network (for a local anvil fork); host/bridge networks are unrepresentable in the API | Rule 9; making the unsafe states unrepresentable is stronger than checking them. |
| D-011 | 2026-12-09 | Analysed sources are copied by `stage_source()` (symlinks preserved, never followed; setuid bits dropped) and the copy is mounted read-only | The customer tree is never mounted; a symlink to a host file cannot leak it into the sandbox (tested). |
| D-012 | 2026-12-09 | Sandbox tests *fail* (not skip) when Docker is missing, unless `QEDRA_SKIP_SANDBOX=1` is set explicitly | Rule 1: no silently green gates. |
| D-013 | 2026-12-09 | `Scope` bounds are `int \| "unbounded" \| "not_applicable"`; a bug needing a dimension marked `not_applicable` is treated as **inside** scope | Conservative: an ambiguous scope counts against us as a potential false PROVEN instead of being excused as a scope gap. |
| D-014 | 2026-12-09 | Honesty rules are enforced in model validators (PROVEN needs `Scope` + `ProofCertificate`; VIOLATED needs a counterexample with `reproduced=True`; an unreproduced candidate can only be UNKNOWN(`not_reproduced`)) | Makes rules 2–3 impossible to break by construction, not just by review. |
| D-015 | 2026-12-09 | Ruff line length 120; `DTZ` rules enabled | Long docstrings carry the semantics; naive datetimes would break velocity windows. |
| D-016 | 2026-12-09 | Docker builds take an optional CA via a BuildKit secret (`--secret id=extra_ca`) | Needed behind TLS-intercepting proxies (this dev environment); a secret mount keeps the CA out of image layers (verified with `docker history`). |
| D-017 | 2026-12-09 | LICENSE placeholder is "all rights reserved" until the owner chooses | Licensing/publishing is the owner's decision (rule 12). |
