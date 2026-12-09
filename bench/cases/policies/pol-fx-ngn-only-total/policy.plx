// rates (configured outside the policy; exact decimals, see spec 5.2):
//   USD->NGN: 1500 from t=0; max_age 24h; bounds ['1400', '1600']
policy fx_ngn_only_total for tool "transfer_funds" {
  goal "no actor moves more than 10,000,000 NGN of value per 24h" within 10 actions
  deny "daily limit" when call.currency == "NGN" and (sum(prev.amount) over 24h where prev.actor == call.actor and prev.currency == "NGN") + call.amount > 10_000_000 NGN
  deny "per-call USD cap" when call.currency == "USD" and call.amount > 5_000 USD
  allow when user.role in ["ops", "finance_lead"]
}
