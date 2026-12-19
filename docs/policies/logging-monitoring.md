# 10. Logging and Monitoring Policy

| | |
|---|---|
| Owner | **[Engineering Lead]** |
| Approved by | **[CEO]** on **[date]** |
| Version | 0.1 (draft) |
| Review | Yearly |

## Purpose

To record the events needed to detect, investigate and prove what happened, to protect those records, and to
notice problems quickly.

## What is logged

| Source | Events | Where |
|---|---|---|
| Guard audit log | Every decision (allow, hold, deny, including errors), approval, rejection, execution result, policy activation and audit pruning | Customer's database, hash-chained; anchors outside the database |
| Guard and API application logs | Startup configuration (without secrets), rate limiting, errors | Standard output (JSON via Caddy and Docker) |
| Dashboard | Sign-ins, failed sign-ins, lockouts, configuration errors | Standard output |
| Edge (Caddy) | Every HTTP request (method, path, status, timing, client address) | Standard output, JSON |
| Metrics | Requests, errors, rate limiting, Guard decisions by verdict, jobs pending | `/metrics` (Prometheus, internal only) |
| Cloud provider | Console and API activity, SSH access, firewall changes | Cloud audit logs **[enable Admin Activity and Data Access logs]** |
| GitHub | Pushes, pull requests, settings changes, access changes | GitHub audit log |
| Backups | Each run and its result | `/var/log/qedra-backup.log` |

**Never logged:** passwords, tokens, keys, full account numbers or card data, held-call arguments. Personal data is
masked.

## Protection and retention

- The audit log is tamper-evident (hash chain), anchored hourly outside the database (`qedra audit anchor`, the Compose `anchor` job run from cron) and
  copied off the host with backups.
- Application logs on operated instances are kept **[30 days]** (Docker log rotation **[configure]**) and, for
  production customers, shipped to a central log store **[choose]** retained **[1 year]**.
- Only operators can read production logs; logs are included in backups where they are evidence.
- Server clocks are synchronised (NTP, default on cloud images) so events can be correlated.

## Monitoring and alerting

| Check | Alert to | **[To set up]** |
|---|---|---|
| Public health check (`/guard/v1/health`, dashboard) every 5 minutes | On-call email/phone | Uptime check in **[Google Cloud Monitoring]** |
| Backup failure | Engineering Lead | Alert on non-zero exit or missing daily backup |
| Audit chain verification failure (`GET /v1/audit/verify`, `qedra audit check-anchors`) | Security Lead (Severity 1) | Daily scheduled check |
| Error rate, rate-limit spikes, lockouts | Engineering Lead | Prometheus alert rules |
| Disk space, CPU, memory | Engineering Lead | Cloud monitoring |

## Review

- Alerts are acknowledged and handled within the times in policy 4.
- The Security Lead reviews cloud and GitHub audit logs for unexpected access or changes **monthly**, and records
  the review.
