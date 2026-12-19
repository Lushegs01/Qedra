# 5. Business Continuity and Disaster Recovery Policy

| | |
|---|---|
| Owner | **[Engineering Lead]** |
| Approved by | **[CEO]** on **[date]** |
| Version | 0.1 (draft) |
| Review | Yearly, and after any restore or major outage |

## Purpose

To keep QEDRA's services and business running through failures and disasters, and to recover data and service
within agreed times.

## Design principle: failure is safe

Guard fails closed: if it is unavailable, agents receive a deny and **no money moves**. An outage therefore costs
availability, not integrity. Recovery must never weaken this (for example by letting agents bypass Guard during an
outage).

## Recovery objectives (QEDRA-operated instances)

| | Target |
|---|---|
| **RTO** (time to restore service) | **[4 hours]** |
| **RPO** (maximum data loss) | **[24 hours]** (nightly backups) |

Customers with stricter needs run QEDRA themselves with a managed, replicated database and several Guard
instances (supported: shared database, shared rate limits and sign-in state, separate workers; see
`docs/DEPLOYMENT.md`, `docs/KUBERNETES.md`), or agree tighter targets in their contract.

## Backups

- `deploy/backup.sh` runs **nightly** (cron, 03:17 UTC) on each operated instance. It backs up every database
  (Guard decisions and audit log, API jobs, dashboard sign-in state), configuration, secrets file, audit exports
  and audit anchors.
- Backups are **encrypted with AES-256** (GPG) before leaving the server and copied to a **private, versioned**
  cloud storage bucket in the same region (`QEDRA_BACKUP_BUCKET`), with public access prevented. Local copies are
  kept **7 days**; remote copies **[30 days]** via the bucket's lifecycle and retention settings.
- The backup passphrase is kept in the company password manager by **[two named people]**. Without it backups
  cannot be read.
- A failed backup (non-zero exit, logged to `/var/log/qedra-backup.log`) is investigated the next working day.
  **[To add: alert on backup failure.]**

## Restore testing

- At least **once a year**, and after any change to the backup scripts, a backup is restored onto a fresh,
  temporary server using `deploy/restore.sh` (`docs/BACKUPS.md`). The test passes when QEDRA starts, sign-in works
  and the audit anchor check passes.
- Each test is recorded: date, backup used, time taken, result, problems found.

## Disaster scenarios

| Scenario | Response |
|---|---|
| Server lost or corrupted | Create a new VM from the deployment guide, restore the latest backup, point DNS to it. |
| Cloud region unavailable | Restore into another region from the bucket (enable dual-region storage for customers who need it **[decision]**). |
| Database corrupted or tampered | Stop services; restore the last backup taken before the problem; verify the audit chain and anchors. |
| Key person unavailable | At least two people can deploy, restore and access the password manager's emergency vault. Procedures are written down in this repository. |
| Source repository unavailable | Every engineer's clone plus the published container images allow rebuilding; **[periodic offline mirror of the repository]**. |
| Payout provider outage | Guard's provider adapters report outcome-unknown or unavailable; nothing is retried automatically; operations follow the provider's status page. |

## Business continuity

- Critical suppliers (cloud, GitHub, payout providers, email) are listed in the vendor register with alternatives
  (policy 6).
- Company records, contracts and credentials are kept in cloud services with MFA, not on single devices.
- This plan is reviewed with the incident response tabletop exercise each year (policy 4).
