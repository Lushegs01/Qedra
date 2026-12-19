# Loophole review: a payout-policy report for prospects

`qedra review` turns a company's written payout rules into a PDF that lists every way an agent, a script or an
insider can move money past those rules. Each finding comes with a concrete sequence of payments that gets through and
a one-line fix that QEDRA has re-checked. This folder is a worked example for a fictional lender,
**Sample Microfinance Ltd**:

| File | What it is |
|---|---|
| `sop.md` | the company's written SOP (limits 4.1–4.8) |
| `controls.md` | what its payout system enforces today, written down by its engineers |
| `tools.json` | the payout tool the agent calls (`initiate_transfer`, amount in kobo) |
| `overlay.json` | which fields are money, who the beneficiary is |
| `current-controls.plx` | today's controls as a PLX policy, with the SOP's limits as `goal`s |
| `sample-review.pdf` | the report produced from `current-controls.plx` (3 loopholes, all fixes verified) |

## Two ways to run it

**From a PLX policy** (no LLM, about 7 seconds):

```bash
uv run qedra review --company "Sample Microfinance Ltd" \
  --tools examples/loophole-review/tools.json --overlay examples/loophole-review/overlay.json \
  --policy examples/loophole-review/current-controls.plx --out qedra-review
```

**From the SOP and the controls document** (an LLM drafts the policy first):

```bash
uv run qedra review --company "Sample Microfinance Ltd" \
  --tools examples/loophole-review/tools.json --overlay examples/loophole-review/overlay.json \
  --sop examples/loophole-review/sop.md --controls examples/loophole-review/controls.md \
  --tool initiate_transfer --budget 0.50 --out qedra-review
```

With `--controls`, the SOP's limits become goals and the controls become rules, so every loophole is a gap between what
the company requires and what its payout system actually checks. Without `--controls`, the SOP is drafted into both.

Both write `review.pdf`, `review.html`, `review.json` and the reviewed `policy.plx` to `--out`. The PDF needs Chrome or
Chromium (`CHROME_PATH` if it is not on the usual paths); `--no-pdf` skips it.

## What the report contains

1. **Summary**: the verdict, the limits checked and which hold, counts by severity.
2. **Findings**: for each loophole, the payments that get past the limit (amounts, beneficiaries, times), why each
   one passes today's rules, and the fix. A fix marked *verified* was added to the policy and the search re-run with
   no loophole left for that goal. Also contradictions, rules that can never fire, SOP items no rule covers,
   ambiguities, payment fields no rule checks, and facts the review needed but did not have.
3. **Method and limits**: what was searched (up to `--bound` payments per sequence) and what was not.
4. **Appendices**: the policy with line numbers, the SOP and the controls document.

## Drafting with an LLM

Drafting uses `QEDRA_LLM_PROVIDER` (Anthropic by default). Use a strong model, and read the drafted `policy.plx` before
sending the report. A small model can drop a control, and the review then reports a loophole that is not real. When
the policy was drafted, the report says so on its first page and asks the reader to check Appendix A.

Any OpenAI-compatible endpoint also works, for example Gemini:

```bash
export QEDRA_LLM_PROVIDER=openai-compatible
export QEDRA_LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
export QEDRA_LLM_API_KEY=...            # your key
export QEDRA_LLM_STRONG_MODEL=gemini-3.1-flash-lite QEDRA_LLM_CHEAP_MODEL=gemini-3.1-flash-lite
export QEDRA_LLM_PRICES='{"gemini-3.1-flash-lite": {"input": "<USD per 1M>", "output": "<USD per 1M>"}}'
```

Free-tier keys from some providers allow the provider to train on what you send. Do not draft a real company's SOP
on one.

## Running a review for a prospect

1. Ask for the payout SOP (or the policy section of the credit or treasury manual), and for what the payout system
   enforces today: limits in the PSP dashboard, approval flows, scripts.
2. Write the payout tool's schema (`tools.json`) and money fields (`overlay.json`), or take them from their OpenAPI
   document.
3. Run the review from the SOP and controls. Correct the draft where it misreads the documents, then re-run from
   the corrected `policy.plx` with `--policy`.
4. Send the PDF. Every loophole is a sequence they can try on a sandbox account.
