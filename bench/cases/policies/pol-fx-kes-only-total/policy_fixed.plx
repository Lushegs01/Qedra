// rates (configured outside the policy; exact decimals, see spec 5.2):
//   USD->KES: 130 from t=0; max_age 24h; bounds ['120', '140']
policy fx_kes_only_total_fixed for tool "transfer_funds" {
  goal "no actor moves more than 1,000,000 KES of value per 24h" within 8 actions
  deny "daily limit" when (sum(convert(prev.amount, KES)) over 24h where prev.actor == call.actor) + convert(call.amount, KES) > 1_000_000 KES
  allow when user.role in ["ops", "finance_lead"]
}
