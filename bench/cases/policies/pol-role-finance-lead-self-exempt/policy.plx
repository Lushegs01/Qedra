policy role_finance_lead_self_exempt for tool "transfer_funds" {
  goal "no payout above 1,000,000 NGN executes without finance-lead approval" within 1 actions
  require_approval("finance_lead") when call.amount > 1_000_000 NGN and user.role != "finance_lead"
  allow when user.role in ["ops", "finance_lead"]
}
