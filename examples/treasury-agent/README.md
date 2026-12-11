# Treasury agent (Guard on-chain)

An agent (`treasury-bot`) runs a stablecoin treasury that owes 960,000 to its depositors and holds 1,000,000 USDC.
Every transaction it proposes goes through `GuardedSigner`, which signs only after Guard allows it.

```
uv run python examples/treasury-agent/demo.py            # needs Foundry's anvil on PATH
uv run python examples/treasury-agent/demo.py --latency 30
```

What happens (two local anvil nodes, nothing leaves the machine):

1. **Unsafe swap blocked.** 90,000 USDC through a thin, lopsided pool with no slippage limit. Simulated on a fork of
   the current block: the treasury would receive about 15,485 USDT and end below its liabilities.
   `post_state.invariant("solvency")` is false, so the rule "breaks solvency" denies it and the call trace, token
   transfers, balance change and invariant before/after are printed. Nothing is signed.
2. **Safe swap signed.** 50,000 USDC through the deep pool with a 49,000 USDT minimum. Solvent afterwards, so Guard
   allows it and the wallet signs; it lands on the chain.
3. **Retry not re-sent.** The agent proposes the same transaction again: Guard returns the original decision and hash.
4. **Held for the CFO.** A USDC approval to a contract outside the `counterparties` allowlist is held. After the CFO
   approves, Guard re-simulates at the new head and only then signs.

Files: `treasury.plx` (the policy, from spec 5.2), `contracts/Treasury.sol` (demo token, pool and treasury; not
production code), `build/contracts.json` (bytecode; a test checks it matches a fresh sandboxed compile).
