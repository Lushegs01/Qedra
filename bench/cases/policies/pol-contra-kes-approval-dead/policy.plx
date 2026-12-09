policy contra_kes_approval_dead for tool "transfer_funds" {
  deny "over cap" when call.amount > 800_000 KES
  require_approval("finance_lead") when call.amount > 1_000_000 KES and beneficiary(call.to).age < 7d
  allow when user.role in ["ops", "finance_lead"]
}
