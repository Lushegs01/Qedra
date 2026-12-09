policy contra_approval_under_cap for tool "transfer_funds" {
  deny "over cap" when call.amount > 1_000_000 NGN
  require_approval("cfo") when call.amount > 2_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
