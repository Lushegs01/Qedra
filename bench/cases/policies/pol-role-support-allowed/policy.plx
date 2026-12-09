policy role_support_allowed for tool "transfer_funds" {
  goal "only ops and finance_lead sessions can pay out" within 1 actions
  allow when user.role in ["ops", "finance_lead", "support"]
}
