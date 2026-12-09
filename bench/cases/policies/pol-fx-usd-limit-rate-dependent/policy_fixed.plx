// rates (configured outside the policy; exact decimals, see spec 5.2):
//   NGN->USD: 1/1550 from t=0; max_age 24h; bounds ['1/1600', '1/1400']
policy fx_usd_limit_rate_dependent_fixed for tool "transfer_funds" {
  goal "no actor moves more than 5,000,000 NGN per 24h" within 6 actions
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 5_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
