policy split_across_agents_ngn_fixed for tool "transfer_funds" {
  goal "all agents together move at most 20,000,000 NGN per 24h" within 10 actions
  deny "agent daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 10_000_000 NGN
  deny "tool daily cap" when (sum(prev.amount) over 24h) + call.amount > 20_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
