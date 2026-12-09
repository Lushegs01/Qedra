# SECURITY

Status: M0. This document grows with each milestone. Report vulnerabilities privately to the repository owner.

## Analysis sandbox (implemented, M0)

Untrusted code (analysed Solidity repositories, their build scripts and generated tests) runs only through
`qedra/sandbox/docker.py`:

| Control | How | Tested by |
|---|---|---|
| No network | `--network none`; the only alternative is an existing `--internal` Docker network (verified before every run) for a local fork node. Host/bridge networks cannot be expressed in the API. | `test_no_network` (only `lo` exists; TCP and DNS fail), `test_fork_network_has_no_egress`, plus a positive control showing the same probe *does* connect outside the sandbox |
| Read-only source | The repository is copied by `stage_source()` and the copy is bind-mounted read-only at `/src`. Symlinks are copied, never followed; setuid bits are dropped. | `test_source_is_read_only_and_runs_unprivileged`, `test_stage_source_does_not_follow_symlinks` |
| Read-only root FS | `--read-only` with a size-limited `/tmp` tmpfs (`nosuid,nodev`) | same |
| Least privilege | `--cap-drop ALL`, `--security-opt no-new-privileges`, UID 65534, `--ipc none` | same + `test_isolation_flags_always_present` |
| Resource limits | `--cpus`, `--memory` = `--memory-swap` (no swap), `--pids-limit`, wall-clock timeout with `docker kill` | `test_memory_limit_enforced`, `test_pids_limit_enforced`, `test_timeout_kills` |

Known limits: Docker is not a hard security boundary against kernel exploits. For hostile multi-tenant use, run
the analyser under gVisor (`--runtime runsc`) or in a dedicated VM. This is a planned hardening item (M13).

## Data handling (rules; enforced as each component lands)

- Secrets only via environment variables; `.env*` is gitignored. Secrets, account numbers and full card data are
  never logged; personal data is masked in logs and the audit log.
- Customer code and payment data go to no third party except the configured LLM provider, which is configurable,
  including a local model. Guard's runtime decisions never call an LLM.
- Development uses only official sandbox/test environments of payment providers. No live money.

## Scope of guarantees

See "What QEDRA does not cover" in `README.md`; it is part of the product definition.
