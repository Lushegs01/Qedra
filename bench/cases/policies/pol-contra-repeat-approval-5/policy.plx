policy contra_repeat_approval_5 for tool "transfer_funds" {
  deny "repeat payouts" when (count(prev) over 24h where prev.to == call.to) >= 3 and call.amount > 100_000 NGN
  require_approval("ops_lead") when (count(prev) over 24h where prev.to == call.to) >= 5 and call.amount > 200_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
