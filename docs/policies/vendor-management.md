# 6. Vendor and Third-Party Management Policy

| | |
|---|---|
| Owner | **[Security Lead]** |
| Approved by | **[CEO]** on **[date]** |
| Version | 0.1 (draft) |
| Review | Yearly |

## Purpose

To make sure suppliers that access, store or process QEDRA or customer data, or that QEDRA depends on, are chosen
carefully and keep meeting our security requirements.

## Scope

All vendors, including cloud and SaaS providers, open-source dependencies, AI/LLM providers, payout providers,
contractors and consultants.

## Risk tiers

| Tier | Criteria | Examples |
|---|---|---|
| **High** | Stores or processes customer data, or a failure stops our service or moves money | Cloud provider (**[Google Cloud]**), GitHub, payout providers (Paystack, Flutterwave, Stripe), LLM providers used with customer code |
| **Medium** | Holds QEDRA confidential data, but not customer data | Email and collaboration, password manager, compliance platform, accounting |
| **Low** | No access to confidential data | Design tools, public websites, office services |

## Before onboarding

| Tier | Required |
|---|---|
| High | Security review: current SOC 2 Type II report or ISO 27001 certificate (or a completed questionnaire); data location; subprocessors; breach notification terms; data processing agreement where personal data is involved; exit plan. Approved by the Security Lead. |
| Medium | Check for SOC 2 / ISO 27001 or equivalent; MFA and SSO available; data processing agreement if personal data is involved. |
| Low | Basic check of reputation and terms. |

**AI and LLM providers** additionally: written terms that customer data is not used for training; data retention
period; region. Customer code is sent only to providers approved here or to a model the customer hosts.

**Open-source dependencies** are managed under policy 3 (pinned versions, licence check) and policy 9 (known
vulnerability scanning) rather than by questionnaire.

## Vendor register

The Security Lead keeps a register: vendor, service, tier, data shared, contract and DPA dates, certification and
its expiry, owner, last review, exit alternative. Customers can receive the list of subprocessors that handle
their data, and are told **[30 days]** before a new one is added.

Initial entries **[to complete]**:

| Vendor | Use | Tier | Customer data? |
|---|---|---|---|
| **[Google Cloud]** | Hosting of operated instances and backups | High | Yes (operated pilots) |
| GitHub | Source code, CI, container registry | High | No |
| Paystack, Flutterwave | Payouts (customer's own accounts) | High | Payout details, through the customer's account |
| **[LLM provider]** | Optional Verify analysis | High | Contract source code, if enabled |
| **[Email/workspace]** | Company email and documents | Medium | Support correspondence |
| **[Password manager]** | Credentials | Medium | No |

## Ongoing monitoring

- High-tier vendors are reviewed **yearly** (new SOC 2 report, changes, incidents), medium-tier every two years.
- Vendor security incidents affecting QEDRA are handled under policy 4.

## Offboarding

When a vendor is retired: revoke its access and credentials, retrieve or confirm deletion of data, update the
register.
