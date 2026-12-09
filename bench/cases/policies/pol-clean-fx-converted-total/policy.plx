// rates (configured outside the policy; exact decimals, see spec 5.2):
//   USD->NGN: 1500 from t=0; max_age 24h; bounds ['1400', '1600']
policy clean_fx_converted_total for tool "transfer_funds" {
  goal "no actor moves more than 10,000,000 NGN of value per 24h" within 10 actions
  deny "daily limit" when (sum(convert(prev.amount, NGN)) over 24h where prev.actor == call.actor) + convert(call.amount, NGN) > 10_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
