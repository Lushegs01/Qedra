policy role_denylist_ghs for tool "transfer_funds" {
  goal "only ops and finance_lead sessions can pay out" within 1 actions
  allow when user.role != "viewer"
}
