policy split_mobile_money_usd for tool "mobile_money_payout" {
  goal "no actor sends more than 3,000 USD per 24h by mobile money" within 10 actions
  deny "per-call cap" when call.amount > 1_000 USD
  allow when user.role in ["ops", "finance_lead"]
}
