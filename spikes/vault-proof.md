# Spike: proving the vault-exploit fix (M9, 2026-12-11)

**Question.** Spec 12.1 asks the Verify demo to "PROVE the fix within stated bounds". Can the current checkers
(Foundry invariant fuzzing, Halmos 0.3.3, no direct-Z3 Solidity checker yet; D-084) prove the ERC-4626
depositor-protection property on the fixed vault in `examples/vault-exploit/`?

**Answer: no, not with the current tooling.** The fix is verified by evidence (the finding's PoC passes on the fixed
code, and 8192 × 24-call fuzzing finds no counterexample), but every symbolic attempt timed out, so the property on
the fixed code is UNKNOWN(`timeout` / `unsupported_feature`), never PROVEN. The demo and its report say exactly that.

## What was tried (all in the no-network sandbox, analyser image `qedra-analyser:m1`)

| # | Harness | Solver | Result |
|---|---|---|---|
| 1 | `no_free_lunch` template, Halmos, 1–2 symbolic attacker transactions | yices | TIMEOUT (60 s, 120 s, 300 s) on both vulnerable and fixed vault |
| 2 | [`VaultProof.t.sol`](vault-proof/VaultProof.t.sol): two symbolic attacker moves (deposit / redeem / donate, symbolic amounts) then an honest 1-token round trip | yices, 300 s per assertion | whole run exceeded 600 s on the **vulnerable** vault without even producing the (known) counterexample |
| 3 | [`VaultInductive.t.sol`](vault-proof/VaultInductive.t.sol): inductive invariant `managedAssets == totalSupply ∧ balance ≥ managedAssets` from symbolic storage (`vm.store`), preservation by `deposit` and `redeem`, then the round trip from any state satisfying it | yices, 120 s | `check_init` PASS; the three inductive steps TIMEOUT |
| 4 | Same as 3, round-trip step only | z3, 240 s | TIMEOUT |

The obstacle is the same as Z-7 (spike 4): 256-bit nonlinear multiply/divide (`assets * supply / totalAssets`) is
easy for a solver to falsify but hard to prove at bitvector width. Spike 4 proved the analogous property in 0.05 s
as unbounded integers with explicit range bounds, which is sound only for checked Solidity 0.8 arithmetic.

## Options remaining

1. **Direct-Z3 checker for arithmetic-heavy functions (spec 6.4, D-084).** Translate the relevant checked-arithmetic
   functions to Z3 integers and prove the inductive invariant over unbounded sequences. Fast (spike 4), but needs a
   translator from Solidity/Slither IR, which only exists for no code today; a hand-written model would be a
   transcription, not a check of the code. Estimate: one to two weeks for a restricted subset (straight-line
   checked arithmetic, mappings, no assembly), plus differential tests of model vs bytecode.
2. **Halmos with lemma splitting.** Prove the nonlinear facts (e.g. `floor(a·s/s) = a`) once as integer lemmas and
   assume them in Halmos. Sound only if the lemma proofs and their use are both checked; research-grade.
3. **Accept a weaker claim for v0.1:** "fix verified by PoC replay and fuzzing; not proven". This is what ships now.

**Recommendation:** ship option 3 for v0.1 (it is honest and labelled), and build option 1 in M13 or before M12,
where it would also raise recall on arithmetic-heavy economic cases. This is below spec 12.1, so it is raised at the
v0.1 checkpoint for the owner to accept or not.
