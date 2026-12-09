policy role_treasury_cfo_exempt for chain "ethereum" {
  goal "no single treasury transaction sends out more than 100,000 USDC" within 1 actions
  deny "breaks solvency" when not post_state.invariant("solvency")
  deny "treasury drain" when balance_change(treasury) < -100_000 USDC and user.role != "cfo"
  allow when agent.id == "treasury-bot"
}
