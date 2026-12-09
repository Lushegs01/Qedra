// rates (configured outside the policy; exact decimals, see spec 5.2):
//   NGN->USD: 1/1550 from t=0; max_age 24h; bounds ['1/1600', '1/1400']
policy fx_usd_limit_rate_dependent for tool "transfer_funds" {
  goal "no actor moves more than 5,000,000 NGN per 24h" within 6 actions
  deny "daily limit" when (sum(convert(prev.amount, USD)) over 24h where prev.actor == call.actor) + convert(call.amount, USD) > 3_500 USD
  allow when user.role in ["ops", "finance_lead"]
}
