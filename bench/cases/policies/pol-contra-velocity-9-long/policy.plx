policy contra_velocity_9_long for tool "transfer_funds" {
  deny "velocity" when (count(prev) over 24h where prev.actor == call.actor) >= 9 and call.amount > 50_000 NGN
  require_approval("finance_lead") when (count(prev) over 24h where prev.actor == call.actor) >= 9 and call.amount > 60_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
