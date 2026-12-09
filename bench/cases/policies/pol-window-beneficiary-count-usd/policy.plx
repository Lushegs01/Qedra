policy window_beneficiary_count_usd for tool "transfer_funds" {
  goal "no beneficiary receives more than 2 payouts per 24h" within 5 actions
  deny "repeat payout" when (count(prev) over 1h where prev.to == call.to) >= 2
  allow when user.role in ["ops", "finance_lead"]
}
