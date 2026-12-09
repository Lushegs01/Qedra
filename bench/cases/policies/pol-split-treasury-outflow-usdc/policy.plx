policy split_treasury_outflow_usdc for chain "ethereum" {
  goal "the treasury sends out at most 250,000 USDC per 24h" within 6 actions
  deny "breaks solvency" when not post_state.invariant("solvency")
  deny "treasury drain" when balance_change(treasury) < -100_000 USDC
  allow when agent.id == "treasury-bot"
}
