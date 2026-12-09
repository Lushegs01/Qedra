policy split_beneficiary_keyed_kes_fixed for tool "transfer_funds" {
  goal "no actor moves more than 2,000,000 KES per 24h" within 8 actions
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 2_000_000 KES
  allow when user.role in ["ops", "finance_lead"]
}
