policy split_count_limit_zar_fixed for tool "transfer_funds" {
  goal "no actor moves more than 30,000 ZAR per 24h" within 6 actions
  deny "per-call cap" when call.amount > 10_000 ZAR
  deny "too many payouts" when (count(prev) over 24h where prev.actor == call.actor) >= 5
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 30_000 ZAR
  allow when user.role in ["ops", "finance_lead"]
}
