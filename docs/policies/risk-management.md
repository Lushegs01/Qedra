# 8. Risk Management Policy

| | |
|---|---|
| Owner | **[Security Lead]** |
| Approved by | **[CEO]** on **[date]** |
| Version | 0.1 (draft) |
| Review | Yearly |

## Purpose

To identify, assess and treat information security risks consistently, so that decisions about security are
deliberate and recorded.

## When risks are assessed

- A full assessment **at least yearly**.
- When something important changes: a new product feature touching money, identity or customer data; a new
  hosting model or region; a new high-tier vendor; a serious incident; new laws or customer requirements.
- Any exception to a policy (policy 1) is recorded as a risk.

## Method

1. **Identify** assets (systems, data, people, suppliers) and what could go wrong (threats and weaknesses).
2. **Rate** each risk for **likelihood** and **impact** from 1 (low) to 5 (very high). Risk score = likelihood ×
   impact.
3. **Treat** each risk:
   - **Mitigate:** add or improve controls (with an owner and a date).
   - **Transfer:** insurance or contract terms.
   - **Avoid:** stop the activity.
   - **Accept:** only within the thresholds below, recorded with a reason and an expiry.
4. **Monitor:** the register is reviewed quarterly; treatment actions are tracked to completion.

| Score | Level | Who may accept |
|---|---|---|
| 1–6 | Low | Security Lead |
| 8–12 | Medium | Security Lead, reported to management |
| 15–25 | High | Management only, for at most 6 months, with a mitigation plan |

## Risk register

Kept by the Security Lead **[in the compliance platform or a spreadsheet]**: ID, description, asset, likelihood,
impact, score, treatment, owner, due date, status, last review.

Starting entries, from the internal security review (`docs/SECURITY_REVIEW.md`) and current status:

| Risk | L | I | Treatment |
|---|---|---|---|
| No external penetration test yet | 3 | 4 | Mitigate: commission a test before general availability **[date]** |
| Verify accuracy not independently measured (M12 not run) | 3 | 4 | Mitigate: run the benchmark; until then, no accuracy claims in sales material |
| Docker is not a hard boundary against kernel exploits for analysed code | 2 | 4 | Mitigate: gVisor or dedicated VMs for hostile multi-tenant use (`SECURITY.md`) |
| Single VM per operated instance (no high availability) | 3 | 3 | Accept for pilots (fails closed); mitigate for production with managed database and several instances |
| Small team: key-person dependency | 3 | 4 | Mitigate: written procedures, two people with access to the emergency vault |
| A customer's policy permits a harmful action | 3 | 4 | Mitigate: policy analysis before activation, shadow-style pilots, customer approval of policies |
| Leaked agent or approver token | 2 | 5 | Mitigate: per-principal tokens, rate limits, maker-checker, rotation procedure (policy 4) |

## Reporting

The Security Lead reports the top risks and treatment progress to management at least quarterly, and the yearly
assessment is approved by management.
