policy role_ops_lead_new_beneficiary for tool "transfer_funds" {
  goal "no payout goes to a beneficiary first seen less than 24h earlier" within 1 actions
  deny "new beneficiary" when beneficiary(call.to).age < 24h and user.role != "ops_lead"
  allow when user.role in ["ops", "ops_lead"]
}
