// allowlist cold-wallets: 0xcold1, 0xcold2
policy contra_cold_wallet_sweep for chain "ethereum" {
  deny "breaks solvency" when not post_state.invariant("solvency")
  deny "treasury drain" when balance_change(treasury) < -100_000 USDC
  allow when tx.to in allowlist("cold-wallets") and balance_change(treasury) < -1_000_000 USDC
  allow when agent.id == "treasury-bot"
}
