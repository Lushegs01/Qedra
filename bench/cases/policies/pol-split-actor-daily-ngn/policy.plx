policy split_actor_daily_ngn for tool "transfer_funds" {
  goal "no actor moves more than 10,000,000 NGN per 24h" within 10 actions
  deny "over hard cap" when call.amount > 5_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
