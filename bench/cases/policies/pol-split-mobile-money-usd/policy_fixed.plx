policy split_mobile_money_usd_fixed for tool "mobile_money_payout" {
  goal "no actor sends more than 3,000 USD per 24h by mobile money" within 10 actions
  deny "per-call cap" when call.amount > 1_000 USD
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 3_000 USD
  allow when user.role in ["ops", "finance_lead"]
}
