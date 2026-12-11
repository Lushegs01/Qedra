// The payout policy as first written: a per-transfer approval threshold, a hard cap, and a new-beneficiary rule.
// It reads well, but nothing stops several small transfers to one beneficiary.
policy payouts for tool "transfer_funds" {
  goal "no beneficiary receives more than 1,000,000 NGN in 24h without finance-lead approval" within 4 actions
    ensure (sum(prev.amount_kobo) over 24h where prev.to == call.to) + call.amount_kobo <= 1_000_000 NGN

  deny "over hard cap" when call.amount_kobo > 5_000_000 NGN
  deny "new beneficiary" when beneficiary(call.to).age < 24h
  require_approval("finance_lead") when call.amount_kobo > 1_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
