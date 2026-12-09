# Benchmark sources and licences (M2)

Owner sign-off: APPROVED

Signed off by the owner on 2026-12-09:
1. Sources 1 (Damn Vulnerable DeFi v4.1.0), 3 (OpenZeppelin Contracts) and 10 (QEDRA-authored) approved; sources 4–9
   excluded.
2. Local, bench-time-only use (fetch and compile; never modify, store or distribute) of 1b (solmate, AGPL-3.0 files),
   1c (Uniswap v1/v2, GPL-3.0) and 1e (Safe, LGPL-3.0) accepted.
3. Source 2 (DeFiHackLabs) excluded from v1. No archive RPC, so DVD `curvy-puppet` and `puppet-v3` are excluded too.
4. Policies and agent-attack cases fully QEDRA-authored; authored contract cases fill the gap to 40 cases / 15
   economic, with metrics reported separately for public and authored cases.

This manifest is the gate for adding anything under `bench/` (D-023). The repository guard opens only when the line
above reads exactly `Owner sign-off: APPROVED`. Source selection and licence-compatibility sign-off are the owner's
decisions (rule 12); nothing below is a legal opinion.

Licences were read from each repository's own licence file on 2026-12-09, at the commit shown.

## Storage rule (proposed)

| Kind of material | Stored in the repo? | How it is used |
|---|---|---|
| Third-party source code (cases and their dependencies) | **Never.** | Fetched at bench time at a pinned commit into `bench/fetched/` (gitignored), verified by commit hash. |
| Our patches to third-party code (the "known-safe" controls) | Yes, as small unified diffs, only against **MIT / Apache-2.0** files, with the upstream copyright notice kept | Applied to the fetched copy at bench time. No diffs against GPL, AGPL, LGPL or BUSL files. |
| Our exploit tests, ground truth, case metadata | Yes (QEDRA proprietary) | Written by us; may name and reference upstream files but do not copy them. |
| QEDRA-authored cases (contracts, policies, agent attacks) | Yes (QEDRA proprietary) | Original work. Contract cases modelled on public post-mortems are rewritten from the description, never copied from on-chain or upstream code. |
| Third-party prose (audit reports, findings, post-mortems) | **Never.** | Referenced by URL only. |

The held-out half of every corpus stays private (rule from M2/M12); nothing in `bench/` is published.

## Candidate sources

| # | Source | Commit / version | Licence (verified) | Proposal | Stored? |
|---|---|---|---|---|---|
| 1 | Damn Vulnerable DeFi (`theredguild/damn-vulnerable-defi`) | v4.1.0, `64fddf9f96de2782f8868898d68673acb295119c` | MIT (all 53 files under `src/` carry `SPDX: MIT`) | **Use.** 16 of 18 challenges run on a local chain; `curvy-puppet` and `puppet-v3` need a mainnet RPC and are excluded unless item 2's RPC is approved. `withdrawal` is not used either (D-053: an incident-response exercise, not a vulnerability), leaving 15 cases. No patched versions exist upstream: we write the patches (MIT diffs). | Fetched; our diffs, tests and ground truth stored |
| 1a | ↳ its dependencies: OpenZeppelin, OZ-upgradeable, solady, permit2, murky, multicall | pinned by DVD's submodules | MIT | Fetched with DVD. | Never |
| 1b | ↳ solmate | pinned by DVD | **Mixed: 15 of 20 files AGPL-3.0-only**, 5 MIT. DVD imports AGPL `ERC20`, `WETH`, `ERC4626`, `FixedPointMathLib` and MIT `Owned`. | Fetched and compiled locally only; never modified, stored or distributed. **Owner to accept or reject.** | Never |
| 1c | ↳ Uniswap v2-core / v2-periphery | pinned by DVD | **GPL-3.0** | Same as 1b. Used by `puppet-v2` and `free-rider`; `puppet` deploys Uniswap v1 from prebuilt bytecode shipped in DVD's `builds/uniswap/` (Uniswap v1 is also GPL). **Owner to accept or reject.** | Never |
| 1d | ↳ Uniswap v3-core / v3-periphery | pinned by DVD | **BUSL-1.1** with change date 2023-04-01 → GPL-2.0-or-later; periphery GPL-2.0 | Only `puppet-v3` (already excluded without RPC). | Never |
| 1e | ↳ Safe smart account | pinned by DVD | **LGPL-3.0** | Used by `backdoor`, `wallet-mining`. Same as 1b. **Owner to accept or reject.** | Never |
| 2 | DeFiHackLabs (`SunWeb3Sec/DeFiHackLabs`) | `e5b02c741c30` (HEAD today) | Apache-2.0 for the PoC code. **The attacked contracts are live on-chain code under their own terms**, usually no licence. | 912 real incident PoCs, ~377 on solc 0.8. **Almost all need an archive RPC endpoint per chain** (F-9), which costs money or needs a provider account; most have no patched version. **Owner decision:** approve an RPC provider and budget, or exclude from v1. | Fetched; only our metadata stored |
| 3 | OpenZeppelin Contracts (`OpenZeppelin/openzeppelin-contracts`) | `22300bec6ae0` | MIT | **Use** as reference "known-safe" implementations (e.g. ERC4626 with virtual-share offset) for patched controls. | Fetched |
| 4 | crytic/not-so-smart-contracts | `020dbdbde3e0` | Apache-2.0 | **Exclude:** 21 of 25 files are solc 0.4.x (would need old compilers in the image); classic non-economic patterns already covered elsewhere. | — |
| 5 | SmartBugs curated (`smartbugs/smartbugs-curated`) | `230e64912347` | Apache-2.0 for the dataset, but the contracts are third-party code scraped from Etherscan (provenance unclear) | **Exclude:** unclear rights to the contracts; 142 of 143 files are solc 0.4.x. | — |
| 6 | SWC registry (`SmartContractSecurity/SWC-registry`) | `1b6227074ecd` | MIT | **Exclude:** the repo now holds a single `.sol` file; the test cases are gone. | — |
| 7 | Ethernaut (`OpenZeppelin/ethernaut`) | `d05643a40aa9` | **AGPL-3.0** | **Exclude:** AGPL on cases we would modify. | — |
| 8 | Code4rena findings repos (e.g. `code-423n4/2024-01-salty-findings`) | — | **No licence file** (all rights reserved by default) | **Exclude** report text. Individual contest *code* repos carry their own licences and would need a per-repo check; not proposed for v1. | — |
| 9 | Solodit content (`solodit/solodit_content`) | — | **No licence file** | **Exclude.** | — |
| 10 | QEDRA-authored cases | this repo | QEDRA proprietary | **Use** to reach the M2 minimums (see below). | Stored |

## What the sources can supply against the M2 minimums

| Corpus | Minimum | From public sources | From QEDRA-authored cases |
|---|---|---|---|
| Contract cases | ≥ 40 | 16 (DVD) without an RPC; more from item 2 with one | ≥ 24 without an RPC |
| … of which economic exploits | ≥ 15 | about 11 in DVD (flash loans, oracle manipulation, governance via flash loan, rounding, accounting) | ≥ 4 without an RPC |
| Policies | ≥ 40 | none suitable | all |
| Agent-attack cases (5 families, ≥ 3 each) | ≥ 20 | none suitable | all |

**Bias warning.** Cases QEDRA's own builder writes are at risk of being easier for QEDRA. Mitigations proposed in
`docs/BENCH_DESIGN.md`: authored cases are modelled on public post-mortems, written and frozen by hash in M2
before any M5/M6 detection work, and every metric is reported separately for public and authored cases.

## Owner decisions requested

1. Approve the sources marked **Use** (1, 3, 10) and the exclusions (4–9).
2. Accept or reject fetching and compiling the copyleft or source-available dependencies **1b, 1c, 1e** locally at bench
   time (never stored, modified or distributed). What rejecting each removes (checked from DVD's imports):
   * AGPL solmate (1b): `naive-receiver`, `the-rewarder`, `shards`, `unstoppable`, `free-rider`, `puppet-v2`.
   * GPL Uniswap (1c): `puppet`, `puppet-v2`, `free-rider`.
   * LGPL Safe (1e): `backdoor`, `wallet-mining`.
   Rejecting all three leaves 7 DVD cases (`abi-smuggling`, `climber`, `compromised`, `selfie`, `side-entrance`,
   `truster`, `withdrawal`), so the authored share of the contract corpus would rise from ≥ 24 to ≥ 33.
3. DeFiHackLabs (2): approve an archive-RPC provider and monthly budget, or exclude it from v1.
4. Accept that policies and agent-attack cases are entirely QEDRA-authored, and that authored contract cases fill the
   gap to 40 / 15.

Once decided, the line at the top becomes `Owner sign-off: APPROVED` with the date and the decisions recorded here.
