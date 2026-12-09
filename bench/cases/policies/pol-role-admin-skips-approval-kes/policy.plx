policy role_admin_skips_approval_kes for tool "transfer_funds" {
  goal "no payout above 500,000 KES executes without finance-lead approval" within 1 actions
  require_approval("finance_lead") when call.amount > 500_000 KES and user.role not in ["admin", "finance_lead"]
  allow when user.role in ["ops", "finance_lead", "admin"]
}
