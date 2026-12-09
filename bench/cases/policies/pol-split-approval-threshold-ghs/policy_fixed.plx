policy split_approval_threshold_ghs_fixed for tool "transfer_funds" {
  goal "no beneficiary receives more than 50,000 GHS per 24h without finance-lead approval" within 6 actions
  require_approval("finance_lead") when (sum(prev.amount) over 24h where prev.to == call.to) + call.amount > 50_000 GHS
  allow when user.role in ["ops", "finance_lead"]
}
