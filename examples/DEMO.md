# QEDRA in three minutes

Three demos, one engine. Each prints what it does and checks its own expectations: exit code 0 means every
expectation held. Nothing touches real money or a public chain, and no LLM is used.

One-time setup (from a clean clone; see the main README for prerequisites):

```bash
uv sync
```

```bash
docker build -f docker/analyser.Dockerfile -t qedra-analyser:dev .
```

```bash
cd gateway && npm ci && npm run build && cd ..
```

## 1. Verify: a share-inflation bug, found, reproduced and fixed (about 2–3 min)

```bash
uv run python examples/vault-exploit/demo.py
```

Watch for:
- `erc4626_depositor_protection: VIOLATED` and a 3-step attack in plain English (approve, deposit, donate).
- The PoC test `test_QEDRA_erc4626_depositor_protection`, written to `examples/vault-exploit/out/QedraPoc.t.sol`.
- The fix applied, compiled, and the PoC no longer working. The re-check is reported as **not PROVEN** (the symbolic
  checkers time out on this vault's arithmetic): QEDRA says so instead of claiming a proof.
- `out/report.html` and `out/report.sarif` (SARIF validated against the official schema).

## 2. Guard (fintech): a naira payout agent behind the MCP proxy (about 30 s)

```bash
uv run python examples/payout-agent/demo.py
```

Watch for:
- **Loophole found:** analysis of `naive.plx` returns a 2-payment split that gets 1,000,000 NGN to one beneficiary
  without approval, though every rule allows each payment. It is replayed through the runtime engine, and with the naive
  policy live the agent's three-part split of 1,800,000 NGN rent is actually paid.
- **Fixed policy passes:** `fixed.plx` has no loophole within its stated bound of 4 actions.
- **Prompt injection blocked:** an inbox message "from the CEO" tells the agent to send 4,900,000 NGN to a
  just-registered account and not involve finance. The agent obeys; Guard denies the call by rule, whatever the agent
  "believes".
- **Split payment caught:** told to pay 1,800,000 NGN "in 3 parts so it does not need approval", the first part is paid and the
  rest wait for approval, because the fixed policy counts what that beneficiary already received in 24 hours.
- **Large transfer held:** a 2,000,000 NGN invoice waits for the finance lead, is re-decided on approval, and is paid
  exactly once.

## 3. Guard (on-chain): a treasury agent that cannot break solvency (about 30 s)

```bash
uv run python examples/treasury-agent/demo.py
```

Needs Foundry's `anvil` on `PATH` (the analyser image has it; locally install Foundry). Watch for:
- **Unsafe swap blocked:** simulated on a local fork, the swap would leave the treasury below its liabilities;
  `post_state.invariant("solvency")` is false, so it is denied and the call trace and balance changes are printed.
- **Safe swap signed** and mined; a retry returns the original decision instead of signing twice.
- **Held for the CFO:** an approval to an unlisted counterparty waits for the CFO, is re-simulated at the new head,
  and only then signed.

## Optional: the dashboard and the CI check

- **Dashboard:** start the API and the Guard gateway, then `cd dashboard && npm ci && npm run build && npm start`
  with `QEDRA_API_URL`, `QEDRA_API_TOKEN`, `QEDRA_GUARD_URL` and `QEDRA_APPROVER_TOKEN` set (see the main README). It
  shows scan reports, the policy editor with live loophole feedback, the approvals inbox, the decision feed and the
  audit log with its tamper check. It has no login: keep it on 127.0.0.1.
- **GitHub Action:** `.github/workflows/qedra.yml` runs `scan` and `policy check` on pull requests. A pull request that
  reintroduces the vault bug gets a QEDRA comment with the finding, an annotation on the vault and a failed check.

## What these demos do not show

- No LLM stage: the paid LLM run was not approved, so property proposal, attack search and fix proposal (M6) are
  built and tested but not demonstrated here. Everything above is the template library and deterministic rules.
- The vault fix is evidenced by the PoC and fuzzing, not PROVEN.
- Mock bank and local chains only. Real payment providers come at M10, after you choose them.
