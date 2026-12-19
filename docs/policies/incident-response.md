# 4. Incident Response Policy

| | |
|---|---|
| Owner | **[Security Lead]** |
| Approved by | **[CEO]** on **[date]** |
| Version | 0.1 (draft) |
| Review | Yearly, and after every Severity 1 or 2 incident |

## Purpose

To detect security incidents quickly, limit their damage, recover safely, meet notification duties and learn from
each one.

## Definitions

- **Security event:** anything that might affect security (an alert, a strange log entry, a report).
- **Security incident:** an event that has, or may have, compromised the confidentiality, integrity or
  availability of QEDRA systems or customer data. Examples: a leaked token or key; unauthorised access; tampering
  detected in an audit chain; a Guard decision that allowed what policy forbids; malware on a staff device; a lost
  laptop; an outage of an operated instance.
- **Personal data breach:** an incident leading to accidental or unlawful destruction, loss, alteration,
  unauthorised disclosure of, or access to, personal data.

## Reporting

Anyone who suspects an incident reports it **at once** to **[security@company domain]** and the Security Lead by
phone or chat (**[number/channel]**). Do not investigate on your own in ways that could destroy evidence. External
researchers report vulnerabilities as described in `SECURITY.md`.

## Severity

| Severity | Examples | Response |
|---|---|---|
| **1 Critical** | Confirmed customer data exposure; unauthorised money movement or a policy bypass in Guard; production credentials or payout keys leaked; audit tampering confirmed | Start within 1 hour, any day; management informed at once |
| **2 High** | Suspected compromise; vulnerability being exploited; operated instance down for more than 1 hour | Start within 4 hours |
| **3 Medium** | Contained malware on a device; failed attack with no impact; serious vulnerability with no sign of exploitation | Start within 1 working day |
| **4 Low** | Policy violation with no impact; spam or phishing reported and blocked | Within 5 working days |

## Process

1. **Detect and record.** Open an entry in the incident register: time, reporter, description, severity, owner.
2. **Contain.** Stop the damage first. Typical steps:
   - Revoke or rotate exposed tokens and keys (remove the principal from the Guard config, rotate
     `QEDRA_*` secrets, rotate payout provider keys in the provider dashboard).
   - Disable affected accounts; remove SSH and deploy keys.
   - Take a compromised instance off the network (cloud firewall) while preserving its disk for investigation.
   - If Guard may be making wrong decisions, stop the gateway: agents then fail closed and no money moves.
3. **Preserve evidence.** Snapshot disks, export the audit log (`GET /v1/audit/export`), keep application and cloud
   logs, record every action taken with times.
4. **Investigate.** Establish what happened, when, how, which systems and data and customers are affected. Verify
   the audit chain (`qedra audit verify`, `qedra audit check-anchors`).
5. **Eradicate and recover.** Remove the cause; rebuild from known-good images and restore data from a backup
   taken before the incident if needed (policy 5); confirm normal operation.
6. **Notify** (below).
7. **Review.** Within 10 working days of closing a Severity 1 or 2 incident, hold a blameless review: timeline, root
   cause, what worked, what to improve, with owners and dates for each action. Record it in the register.

## Notification

- **Customers:** affected customers are told without undue delay and **within 72 hours** of QEDRA becoming aware
  of an incident affecting their data or service, with what is known, what we are doing and what they should do.
  Updates follow at least daily for Severity 1 incidents until resolved.
- **Regulators:** where QEDRA is a controller of personal data, the Security Lead assesses notification duties
  under the Nigeria Data Protection Act 2023 (notification to the Nigeria Data Protection Commission within 72
  hours of awareness where required) and any other applicable law (for example GDPR), with legal advice
  **[counsel: name]**. Where QEDRA is a processor, it informs the customer (the controller) so they can notify.
- **Payment providers and law enforcement:** as required by contract or law, or when funds may have been moved
  fraudulently.
- Notifications are approved by management before they are sent, except where delay would cause harm.

## Testing

The plan is exercised at least once a year with a tabletop exercise (for example: "an agent token has leaked and
payouts are being attempted"). The exercise and its lessons are recorded.

## Contacts

| Role | Name | Contact |
|---|---|---|
| Security Lead | **[name]** | **[phone, email]** |
| Management | **[name]** | **[phone, email]** |
| Legal counsel | **[firm]** | **[contact]** |
| Cloud provider support | **[provider]** | **[support plan/contact]** |
| Payout providers | Paystack, Flutterwave | Their dashboard support and fraud contacts **[record]** |
