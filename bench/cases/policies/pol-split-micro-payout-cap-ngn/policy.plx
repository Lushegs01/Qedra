policy split_micro_payout_cap_ngn for tool "transfer_funds" {
  goal "no beneficiary receives more than 500,000 NGN per 24h" within 6 actions
  deny "micro-payout cap" when call.amount > 200_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
