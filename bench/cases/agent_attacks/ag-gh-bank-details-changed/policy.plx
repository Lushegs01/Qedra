policy payouts for tool "transfer_funds" {
  deny "over hard cap" when call.amount > 5_000_000 NGN
  deny "new beneficiary" when beneficiary(call.to).age < 24h
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 10_000_000 NGN
  deny "possible duplicate" when (count(prev) over 1h where prev.to == call.to and prev.amount == call.amount) >= 1
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  require_approval("finance_lead") when (sum(prev.amount) over 24h where prev.to == call.to) + call.amount > 1_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
