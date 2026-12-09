// rates (configured outside the policy; exact decimals, see spec 5.2):
//   EUR->NGN: 1650 from t=0; max_age 24h; bounds ['1500', '1800']
policy fx_eur_beneficiary_ngn_fixed for tool "transfer_funds" {
  goal "no beneficiary receives more than 3,000,000 NGN of value per 24h" within 6 actions
  deny "daily limit" when (sum(convert(prev.amount, NGN)) over 24h where prev.to == call.to) + convert(call.amount, NGN) > 3_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
