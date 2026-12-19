# Payment provider quirks (M10)

Observed against each provider's **test mode** only, on 2026-12-13 (Paystack re-checked 2026-12-19). Nothing here was
seen with a live key; the adapters refuse live keys unless constructed with `live=True`.

## Paystack (`qedra/adapters/payments/paystack.py`)

| # | Quirk | How QEDRA handles it |
|---|---|---|
| P-1 | Test transfers always succeed (official docs). Failure paths cannot be produced in the sandbox. | Failure handling is covered by unit tests with a mock transport, not by the sandbox. |
| P-2 | `GET /bank/resolve` with bank code `001` resolves any 10-digit account as a "TEST ACCOUNT". Other bank codes are resolved against the **real** bank, even in test mode, and return the real account holder's name. | Probes and tests use bank `001` only. A real name returned during development was not recorded anywhere. |
| P-3 | Test mode allows only a few real-bank resolves per day (undocumented limit, observed). | Not relied on. |
| P-4 | `POST /transferrecipient` with `type: nuban` fails in test mode for bank `001` ("Cannot resolve account", `invalid_bank_code`; `001` is not in `GET /bank`) and for test accounts on real bank codes (`011`, `058`), re-checked 2026-12-19. A recipient with `type: authorization`, made from a successful test card charge's `authorization_code`, **is** created (`domain: test`). | Resolved for testing: `PaystackProvider.use_recipient(account, bank, "RCP_...")` sends a beneficiary's transfers to an existing recipient, after fetching it and checking it is active, NGN and from the same mode. The Paystack gate test (`tests/integration/test_provider_sandbox_paystack.py`) uses a card recipient. |
| P-8 | `POST /transfer` in test mode answers "You cannot initiate third party payouts as a starter business" (`transfer_unavailable`, 2026-12-19). **Blocks the M10 success path.** | Classified as rejected (nothing moved; status lookup finds no transfer). Open: the owner must upgrade the Paystack business from Starter to Registered in the Paystack dashboard. Guard's side passed: the over-cap transfer was denied and never reached Paystack. |
| P-5 | Transfer references must be lowercase `[a-z0-9_-]`, up to 100 characters. | The adapter refuses any other reference before calling Paystack. |
| P-6 | A transfer can wait for an OTP (`status: otp`) unless "Confirm transfers before sending" is off. | Mapped to PENDING with `failure_code="otp_required"`; never treated as sent. |
| P-7 | Responses carry `domain: test|live`. | Every recipient and receipt is checked; a `live` answer under a test key raises `LiveModeRefusedError` before any money call. |

## Flutterwave v3 (`qedra/adapters/payments/flutterwave.py`)

| # | Quirk | How QEDRA handles it |
|---|---|---|
| W-1 | `POST /v3/transfers` returns HTTP 400 "Please enable IP Whitelisting to access this service" **even in test mode**. This container's outgoing address changes between calls (11 addresses seen in 160.79.106.144–158). Cleared by the owner on 2026-12-13 (see W-7). | Classified as a rejection (nothing moved). |
| W-7 | Once IP whitelisting was enabled (owner, 2026-12-13), `POST /v3/transfers` in test mode returned HTTP 400 "merchant is not enabled to make transfers." The whitelist error is gone, so W-1 is cleared. **Blocks the M10 sandbox run.** | Classified as rejected; nothing was created (status lookup by reference finds no transfer). Open: transfers must be enabled on the Flutterwave account. |
| W-9 | References ending `_PMCK` (success) and `_PMCK_ST_F` (failure) skip the funds check but stayed `NEW` for over 4 minutes (2026-12-13); the status API never reported the simulated outcome. | Reported as pending (outcome unknown), never as success. Not usable as gate evidence. |
| W-2 | Transfer amounts are in whole currency units in practice (the docs don't state the unit). | The adapter refuses any NGN amount that isn't a whole number of naira, rather than rounding. |
| W-3 | Status lookup is by reference via `GET /transfers?reference=`, which returns a list. | 0 matches → rejected (`not_found`); more than 1 → unavailable (outcome unknown), never a guess. |
| W-4 | Webhooks use a static shared `verif-hash` header, not a signature. | Not used for decisions; status is always re-read from the API. |
| W-5 | Sandbox outcomes are forced with reference suffixes (`_PMCK`, `_PMCK_ST_F`, `DU_<minutes>`); account `0690000036` on bank `044` is a blacklisted test account. | Planned for the M10 gate tests once W-1 is cleared. |
| W-6 | A reused reference is refused with HTTP 400 "Payout with this ref already exists", whether or not the amount changed (measured 2026-12-13). | A second safety net behind Guard's own idempotency; classified as rejected. |
| W-8 | Test-mode transfers are accepted, given an id and start `NEW`, then fail with "DISBURSE FAILED: Insufficient funds in customer wallet" when the test NGN wallet is empty (balance 0 on 2026-12-13). **Blocks the M10 success path.** | Reported as `failed` with Flutterwave's reason; Guard records the execution. Open: the test wallet must be funded. |

## Stripe Connect (`qedra/adapters/payments/stripe.py`)

Written from Stripe's public API documentation and tested only against simulated answers: **no Stripe account has
been connected yet, so nothing here has been measured.** Run it against a Stripe test-mode key before relying on it.

| # | Behaviour | What the adapter does |
|---|---|---|
| S-1 | Payouts go to a Connect **connected account** (`acct_...`), not to a bank account number; Stripe pays the bank. | `account_number` must be an `acct_` id; `bank_code` is ignored. A beneficiary "exists" only when its `transfers` capability is `active`. |
| S-2 | A created transfer has already moved the money to the connected account's balance; there is no pending state. | Reported as succeeded. `reversed` → reversed; a partial reversal → reversed (`partial_reversal`), never success. |
| S-3 | `Idempotency-Key` returns the original answer for a repeat (header `Idempotent-Replayed: true`) and refuses the same key with different parameters; keys expire after about 24 hours. | Key `qedra-<reference>`; a replay is reported as `duplicate`. Guard's own idempotency still applies beyond Stripe's window. |
| S-4 | 409 means a request with the same key is still being processed. | Outcome unknown on the money-moving call. |
| S-5 | Amounts are in the smallest unit; zero-decimal currencies (JPY, UGX, XOF...) in whole units; three-decimal ones (KWD, BHD...) in multiples of 10. | Sends QEDRA's exact minor units; refuses a three-decimal amount Stripe would round, and any token (USDC etc.). |
| S-6 | Every object carries `livemode`. | A live key needs `live=True`; a `livemode: true` answer under a test adapter is refused before use. |
| S-7 | Lookup by reference uses `GET /v1/transfers?transfer_group=`. | 0 matches → rejected (`not_found`); more than 1 → unavailable, never a guess. |

## Shared failure rules (`qedra/adapters/payments/http_provider.py`)

- Could not connect → **unavailable** (nothing sent).
- Timeout, 5xx or unreadable body on a call that can move money → **outcome unknown** (`ProviderTimeoutError`); Guard does not retry it as new.
- 401/403/429 → unavailable. Any other 4xx or `status: false` → **rejected** (nothing moved).
