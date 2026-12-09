policy window_12h_ngn_fixed for tool "transfer_funds" {
  goal "no actor moves more than 5,000,000 NGN per 24h" within 4 actions
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 5_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
