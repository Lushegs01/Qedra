// rates (configured outside the policy; exact decimals, see spec 5.2):
//   USD->KES: 130 from t=0; max_age 24h; bounds ['120', '140']
policy fx_kes_only_total for tool "transfer_funds" {
  goal "no actor moves more than 1,000,000 KES of value per 24h" within 8 actions
  deny "daily limit" when call.currency == "KES" and (sum(prev.amount) over 24h where prev.actor == call.actor and prev.currency == "KES") + call.amount > 1_000_000 KES
  deny "per-call USD cap" when call.currency == "USD" and call.amount > 7_000 USD
  allow when user.role in ["ops", "finance_lead"]
}
