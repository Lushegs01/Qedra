# 7. Data Classification, Handling and Retention Policy

| | |
|---|---|
| Owner | **[Security Lead]** |
| Approved by | **[CEO]** on **[date]** |
| Version | 0.1 (draft) |
| Review | Yearly |

## Purpose

To classify data by sensitivity, handle each class appropriately, respect privacy law and keep data no longer than
needed.

## Classification

| Class | Definition | Examples |
|---|---|---|
| **Restricted** | Disclosure could cause serious harm to customers or QEDRA, or move money | Customer data in operated instances (payout details, audit logs, held-call arguments); secrets (tokens, keys, backup passphrase, `deploy/.env`); customer source code; backups |
| **Confidential** | Internal; disclosure would harm QEDRA | QEDRA source code (the repository is private and proprietary), roadmaps, contracts, security reviews, financials |
| **Internal** | For staff; low harm if disclosed | Internal procedures, meeting notes |
| **Public** | Approved for publication | Website, published documentation, marketing |

Unlabelled data is treated as **Confidential**.

## Handling rules

| Rule | Restricted | Confidential | Internal |
|---|---|---|---|
| Where it may be stored | Customer's or QEDRA-operated production systems and encrypted backups only; secrets only in environment variables, the secret files written by `deploy/init.py` (mode 0600) or the password manager | Company systems approved under policy 6 | Company systems |
| On laptops | Never customer data; secrets only in the password manager | Allowed on encrypted, managed devices | Allowed |
| Sharing | Only with people who need it for their work; never by email or chat in clear | Need to know | Staff |
| In logs | Never (personal data masked; secrets never logged) | Avoid | Allowed |
| In AI tools | Never, except through providers approved under policy 6 for that purpose | Only approved tools | Approved tools |
| Encryption | In transit and at rest, always (policy 11) | In transit and at rest | In transit |

## Personal data and privacy

- QEDRA processes the minimum personal data needed: identities of users and approvers, and payout beneficiary
  details contained in tool calls. It does not need card numbers or special-category data, and must not store card
  numbers.
- **Masking:** personal data is masked in the audit log and logs at write time; exports never unmask. Only held
  calls' arguments are kept unmasked, to execute them exactly as approved.
- **Roles:** for operated instances QEDRA acts as **processor** for the customer (controller) under a data
  processing agreement **[template to create]**. For its own staff and sales data, QEDRA is controller.
- **Law:** QEDRA complies with the Nigeria Data Protection Act 2023 and, where applicable, the GDPR and other local
  laws **[counsel to confirm]**: lawful basis, transparency (privacy notice **[to publish]**), data subject rights
  (handled through the controller within statutory time limits), registration and annual compliance audit with
  the Nigeria Data Protection Commission where required **[confirm thresholds]**, and safeguards for transfers
  outside the country.
- Customer data is never used to develop or test QEDRA, or to train models.

## Retention and deletion

| Data | Retention |
|---|---|
| Guard actions (finished) | Customer-configured (`retention` in the Guard config); never shorter than the longest policy window + 24 hours; held actions never dropped |
| Audit log | Until exported and verified, then prunable per customer configuration (`qedra guard retain`); exports kept by the customer |
| Operated pilot data and backups | Deleted within **[30 days]** after the pilot or contract ends, or sooner on request; deletion confirmed in writing |
| Local backups on servers | 7 days; remote backups per bucket policy **[30 days]** |
| Staff and business records | As required by law **[counsel: e.g. tax records 6 years]** |

Deletion uses the provider's secure deletion (deleting VMs, disks and bucket objects including versions);
physical media are handled by the cloud provider under its certifications.
