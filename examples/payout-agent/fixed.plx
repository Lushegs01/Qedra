// The same policy after the loophole report: the approval threshold also applies to what one beneficiary has
// received in the last 24 hours, and the agent's daily total is capped.
policy payouts for tool "transfer_funds" {
  goal "no beneficiary receives more than 1,000,000 NGN in 24h without finance-lead approval" within 4 actions
    ensure (sum(prev.amount_kobo) over 24h where prev.to == call.to) + call.amount_kobo <= 1_000_000 NGN

  deny "over hard cap" when call.amount_kobo > 5_000_000 NGN
  deny "new beneficiary" when beneficiary(call.to).age < 24h
  deny "daily limit" when (sum(prev.amount_kobo) over 24h where prev.actor == call.actor) + call.amount_kobo > 10_000_000 NGN
  require_approval("finance_lead") when call.amount_kobo > 1_000_000 NGN
  require_approval("finance_lead") when (sum(prev.amount_kobo) over 24h where prev.to == call.to) + call.amount_kobo > 1_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
