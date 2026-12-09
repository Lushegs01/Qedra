policy window_velocity_count_ngn_fixed for tool "transfer_funds" {
  goal "no actor makes more than 5 payouts per hour" within 8 actions
  deny "velocity" when (count(prev) over 10m where prev.actor == call.actor) >= 3
  deny "hourly count" when (count(prev) over 1h where prev.actor == call.actor) >= 5
  allow when user.role in ["ops", "finance_lead"]
}
