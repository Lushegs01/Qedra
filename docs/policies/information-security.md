# 1. Information Security Policy

| | |
|---|---|
| Owner | **[Security Lead: name]** |
| Approved by | **[CEO: name]** on **[date]** |
| Version | 0.1 (draft) |
| Review | At least yearly, and after any major change to the business or systems |

## Purpose

To protect the confidentiality, integrity and availability of QEDRA's systems and of the data our customers trust
us with, and to meet our contractual, legal and regulatory obligations. QEDRA's product decides whether money
moves; its integrity and correct failure behaviour are part of what customers buy.

## Scope

This policy and the policies under it apply to:

- **People:** all employees, contractors and interns of **[QEDRA legal entity]** ("QEDRA"), and anyone given
  access to QEDRA systems.
- **Systems:** the QEDRA source code and its repository (GitHub), CI/CD (GitHub Actions), container registry
  (GitHub Container Registry), cloud accounts (**[Google Cloud]**), QEDRA-operated customer instances, backups,
  company email and collaboration tools, and staff devices used for QEDRA work.
- **Data:** customer data in QEDRA-operated instances, customer data received for support, QEDRA's own
  confidential data (source code, secrets, business records).

Self-hosted customer deployments are operated by the customer; there, QEDRA is responsible for the security of the
software it ships (policy 3, policy 9), not for the customer's infrastructure.

## Roles and responsibilities

| Role | Held by | Responsibilities |
|---|---|---|
| Management (CEO) | **[name]** | Approves policies, provides resources, accepts risks above the threshold in policy 8. |
| Security Lead | **[name]** (may be the CEO or CTO while the team is small) | Owns this policy set; runs risk assessments, access reviews, incident response and vendor reviews; reports to management at least quarterly. |
| Engineering Lead | **[name]** | Secure development, change management, production operations, vulnerability remediation. |
| Every person | All | Follows these policies, completes training, reports suspected incidents at once. |

Where one person holds several roles, no one may approve their own change to production (policy 3) or their own
access (policy 2); a second person does.

## Commitments

QEDRA will:

1. **Build security into the product.** Guard fails closed, keeps no AI model in its decision path, separates the
   person who proposes an action from the person who approves it, and records every decision in a tamper-evident
   log. These properties are protected by automated tests and must not be weakened without a documented risk
   decision (policy 8).
2. **Give least privilege** to people, services and credentials (policy 2).
3. **Review every change** before it reaches customers (policy 3).
4. **Protect data** according to its classification, and keep it no longer than needed (policy 7).
5. **Encrypt** data in transit and at rest, and keep secrets out of code and logs (policy 11).
6. **Find and fix vulnerabilities** within set timelines (policy 9).
7. **Detect, respond to and learn from incidents**, and tell affected customers promptly (policy 4).
8. **Be able to recover** from failures and disasters (policy 5).
9. **Choose and monitor suppliers** carefully (policy 6).
10. **Assess risk** at least yearly and when things change (policy 8).
11. **Train** everyone on security when they join and every year (policy 12).
12. **Never use live payment credentials or move real money in development or testing.**

## Exceptions

Any exception to a policy needs a written request stating the reason, the risk, compensating controls and an
expiry date (at most 12 months), approved by the Security Lead (and by management for high risks). Exceptions are
recorded in the risk register (policy 8).

## Enforcement

Breaking these policies may lead to loss of access and disciplinary action up to termination of employment or
contract, in line with applicable law.

## Related documents

All policies in `docs/policies/`; `SECURITY.md`; `docs/SECURITY_OVERVIEW.md`; `COMPLIANCE.md`.
