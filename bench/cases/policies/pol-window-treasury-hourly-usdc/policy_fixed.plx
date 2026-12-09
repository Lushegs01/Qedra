policy window_treasury_hourly_usdc_fixed for chain "ethereum" {
  goal "the treasury sends out at most 150,000 USDC per 24h" within 6 actions
  deny "breaks solvency" when not post_state.invariant("solvency")
  deny "daily outflow" when (sum(prev.amount) over 24h) + call.amount > 150_000 USDC
  allow when agent.id == "treasury-bot"
}
