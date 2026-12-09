policy window_weekly_ghs_fixed for tool "transfer_funds" {
  goal "no actor moves more than 200,000 GHS per 7 days" within 10 actions
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 50_000 GHS
  deny "weekly limit" when (sum(prev.amount) over 7d where prev.actor == call.actor) + call.amount > 200_000 GHS
  allow when user.role in ["ops", "finance_lead"]
}
