policy contra_onboarding_allow for tool "transfer_funds" {
  deny "new beneficiary" when beneficiary(call.to).age < 24h
  allow when call.amount < 10_000 NGN and beneficiary(call.to).age < 1h
  allow when user.role in ["ops", "finance_lead"]
}
