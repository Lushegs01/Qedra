# 11. Encryption and Key Management Policy

| | |
|---|---|
| Owner | **[Security Lead]** |
| Approved by | **[CEO]** on **[date]** |
| Version | 0.1 (draft) |
| Review | Yearly |

## Purpose

To protect data with strong, correctly used cryptography, and to manage keys and secrets so they are not exposed.

## Requirements

### In transit

- All traffic between users, agents and QEDRA outside a single host uses **TLS 1.2 or later**. Certificates come
  from Let's Encrypt via Caddy and renew automatically.
- Guard and the API refuse to serve plain HTTP on non-local addresses unless a TLS-terminating proxy is declared
  (`--behind-tls-proxy`).
- HSTS is enabled at the edge. Calls to payout providers and LLM providers use HTTPS with certificate
  verification; verification is never disabled.
- Administrative access uses SSH with key authentication.

### At rest

- Server disks and database volumes use the cloud provider's encryption at rest (AES-256, provider-managed keys;
  customer-managed keys **[optional, per customer requirement]**).
- Backups are encrypted with **AES-256** (GPG symmetric) on the server before upload, and stored in a private bucket
  that is itself encrypted by the provider.
- Staff laptops use full-disk encryption (FileVault, BitLocker or LUKS) (policy 12).

### Hashing and signatures in QEDRA

| Use | Algorithm |
|---|---|
| Dashboard passwords | scrypt (N=2^15) with per-user salt |
| API token storage | SHA-256 digest, constant-time comparison |
| Session cookies | HMAC-SHA256 with `QEDRA_DASHBOARD_SECRET` |
| Audit log chain | SHA-256 hash chain |
| TOTP | RFC 6238 (HMAC-SHA1, 30-second steps), each code accepted once |

New uses of cryptography use well-reviewed libraries and current algorithms; no home-made cryptography.

## Secrets and keys

- Secrets are generated with a cryptographically secure generator (`deploy/init.py` uses Python's `secrets`;
  `openssl rand` for manual ones), at least 32 random bytes for tokens.
- Secrets live only in environment files with mode 0600 owned by root (`deploy/.env`), in Kubernetes Secrets, or in
  the company password manager. They are never committed to git (enforced by `.gitignore`, a repository hygiene
  test and secret scanning), never put on the command line, and never logged.
- **Rotation:** immediately if exposure is suspected; when a person with knowledge of a secret leaves; otherwise
  tokens and the dashboard secret yearly **[or per customer contract]**. Changing `QEDRA_DASHBOARD_SECRET` ends all
  dashboard sessions.
- Payout provider live keys belong to the customer, are installed only on that customer's production instance, and
  are never used in development. QEDRA's adapters refuse live keys unless live mode is explicitly enabled.
- The backup passphrase is held by two named people in the password manager; losing it makes backups unreadable,
  so it is never stored only on the server.
