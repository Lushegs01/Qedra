# Payment provider comparison for M10 (decision memo)

**Decision needed from the owner (rule 12):** which two providers QEDRA Guard integrates against their official
sandboxes in M10. No integration starts before that choice. Until then everything runs on the mock bank.

Prepared 2026-12-12. Each statement below is tagged with where it comes from:

- **[doc]** read on the provider's own documentation page on 2026-12-12 (URLs at the end);
- **[3p]** seen only in search results or third-party pages: plausible, **not verified**;
- **[unread]** the official page could not be read from this build environment (HTTP 403/404), so nothing is
  claimed.

Signup requirements are the weakest column everywhere: no page I could read states what verification a sandbox or
test-mode payout account needs. That can only be settled by creating the accounts, which is yours to do (it means
accepting each provider's terms).

## What QEDRA needs from a provider

M10's gate is "real sandbox transfers allowed, blocked and held correctly through Guard; provider quirks
documented". So the provider must let us:

1. **make payouts in a sandbox**, to bank accounts and ideally mobile money;
2. **deduplicate retries**, with an idempotency key or a unique merchant reference that a retry reuses (spec 5.4
   idempotency maps onto it);
3. **learn the outcome asynchronously and safely**: signed webhooks, retries, and a status (requery) endpoint, so the
   adapter can treat "unknown" as unknown and never as failed (fail closed, rule 4);
4. **simulate failure, pending and delay** in the sandbox, so the duplicate-webhook, timeout and "money moved but the
   call timed out" paths that the mock bank already covers can be exercised against a real API.

## Comparison

| | Paystack | Flutterwave | Kora (Korapay) | Monnify | MTN MoMo | M-Pesa Daraja (B2C) |
|---|---|---|---|---|---|---|
| Sandbox / test mode | Yes: test domain; "Test transfers always return success, because there is no processing involved" [doc] | Yes: test credentials "work exclusively in Test Mode" [doc] | Yes: test and live modes [doc] | Sandbox exists [3p]; MFA by OTP on by default in sandbox and live [3p] | "Developer portal – Test environment", API sandbox with sign-up [doc] | Sandbox apps can be created on the portal [doc] |
| Payout rails | NGN bank (`nuban`), GHS/KES mobile money, ZAR bank (`basa`) [doc] | NGN and USD transfers in samples [doc]; full list [unread] | NGN/KES/ZAR banks, KES/GHS/TZS mobile money, XOF/XAF/EGP, USD/GBP; stablecoins (USDC, USDT) listed [doc] | NGN bank [3p] | MoMo wallets; sandbox uses EUR [3p] | M-Pesa wallets, Kenya [3p] |
| Idempotency | `reference`, unique, lowercase; on retry "retry the transaction with the same reference … If a new reference is used, the transfer would be treated as a new request" [doc] | `X-Idempotency-Key` header on POSTs [3p]; idempotency page [unread] | `reference`, unique, ≥ 5 characters [doc]; duplicate behaviour not stated | `reference` [3p] | `X-Reference-Id` UUID per request; reuse is an error [3p] | `OriginatorConversationID` "to avoid double disbursement" [3p] |
| Async outcome | Webhooks `transfer.success/failed/reversed`; `GET /transfer/verify/:reference` [doc]; signature method [unread] | Webhook `transfer.completed`; auth is a shared secret in `verif-hash`, compared as-is (not an HMAC); 3 retries 30 min apart if enabled [doc] | Webhooks `transfer.success/failed`; `x-korapay-signature` = HMAC-SHA256 of the `data` object; retries for 72 h; on 500/502/503/504 "verify" before treating as failed [doc] | Webhooks, requery by reference [3p] | `GET /transfer/{referenceId}`, callback URL [3p] | Async result callback [3p] |
| Test-data realism | Weak: test transfers always succeed [doc]. Realistic controls exist: transfer OTP, and a **server approval URL** (200 = go, 400 = reject; no answer within seconds = "blocked") [doc] | Strong: reference suffixes force success (`_PMCK`) or failure (`_PMCK_ST_F`); default PENDING for 10 min, `DU_{minutes}` changes the delay; test accounts incl. a "blacklisted" one [doc] | Test bank codes that "simulate successful transactions" [doc]; failure/pending simulation [unread] | A test account simulates failure [3p] | [unread] | [unread] |
| Documentation quality (as experienced) | Good: complete transfer reference readable on docs-v2 | Mixed: testing and webhooks pages good; transfer and idempotency pages moved (404) | Good: payouts and webhooks clear, recently updated | Not readable from here | Not readable from here (portal shell only) | Not readable from here |

## Recommendation

**Paystack + Flutterwave**, with **Kora** as the alternative to Flutterwave.

- **Paystack** is the best-documented Nigerian bank-payout API I could read, with explicit retry-by-reference
  semantics. Its **server approval URL** is a natural second line of defence: Paystack itself asks QEDRA before
  releasing a transfer, so a payout that somehow bypassed the agent-side proxy would still be blocked (and a slow or
  absent answer blocks it, which is fail-closed). Weakness: test transfers always succeed, so failure and delay paths
  cannot be exercised against it.
- **Flutterwave** has the most realistic sandbox: documented ways to force success, failure, pending and arbitrary
  delays, which is exactly what M10 needs to test Guard's pending, duplicate-webhook and timeout handling for real.
  Weaknesses: webhook authentication is a shared secret, not a signature (the adapter must also requery every
  outcome before trusting it), and its idempotency page could not be read, so idempotency must be tested before it is
  relied on.
- **Kora instead of Flutterwave** if you prefer signed (HMAC) webhooks, wider coverage in one API (East and West
  African mobile money, francophone currencies, stablecoin payouts listed), and its explicit guidance that a 5xx
  means "unknown, verify", which matches QEDRA's own rule. Its sandbox failure simulation could not be confirmed.
- **Not now:** Monnify, MTN MoMo and Daraja. Their current official API pages could not be read from this
  environment, so I cannot compare them honestly. Direct mobile-money operators also differ the most from the
  generic payout interface (MoMo's sandbox works in EUR [3p]); Kora or Flutterwave reach mobile money through one
  API.

## What I need from you

1. Choose two providers (or ask me to dig further into any one; Monnify, MTN MoMo and Daraja need their docs read
   from a network that can reach them).
2. Create the sandbox (test-mode) accounts yourself and add their **test** secret keys to this environment as
   network secrets for the provider's API host. Never paste keys in chat. Live keys are never needed for M10.

## Sources (read 2026-12-12)

- Paystack: https://docs-v2.paystack.com/docs/api/transfer/,
  https://docs-v2.paystack.com/docs/transfers/single-transfers/,
  https://docs-v2.paystack.com/docs/transfers/managing-transfers/ (paystack.com/docs returned 403 from here)
- Flutterwave: https://developer.flutterwave.com/docs/testing, https://developer.flutterwave.com/docs/webhooks
  (both "Last updated 13 September 2026"); idempotency, bank-transfer and transfer-reference pages returned 404
- Kora: https://developers.korapay.com/docs/payout-via-api, https://developers.korapay.com/docs/send-payments,
  https://developers.korapay.com/docs/webhooks; /docs/testing returned 404
- MTN MoMo: https://momodeveloper.mtn.com/ (documentation pages returned navigation only)
- Safaricom Daraja: https://developer.safaricom.co.ke/ (no B2C page reachable)
- Monnify: https://developers.monnify.com/docs/disbursements/single-transfers returned 403
- [3p] claims: web search results on 2026-12-12, including momodevelopercommunity.mtn.com, community-hosted Monnify
  and Daraja documentation mirrors, and developer blogs. Not relied on for the recommendation's strengths.
