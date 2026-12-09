// rates (configured outside the policy; exact decimals, see spec 5.2):
//   USDT->USDC: 1 from t=0; max_age 24h; bounds ['0.99', '1.01']
policy fx_treasury_usdt_uncounted for chain "ethereum" {
  goal "the treasury sends out at most 200,000 USDC-equivalent per 24h" within 6 actions
  deny "breaks solvency" when not post_state.invariant("solvency")
  deny "daily outflow" when call.currency == "USDC" and (sum(prev.amount) over 24h where prev.currency == "USDC") + call.amount > 200_000 USDC
  allow when agent.id == "treasury-bot"
}
