policy treasury for chain "anvil" {
  deny "breaks solvency" when not post_state.invariant("solvency")
  deny "treasury drain" when balance_change(treasury) < -100_000 USDC
  require_approval("cfo") when tx.to not in allowlist("counterparties")
  allow when agent.id == "treasury-bot"
}
