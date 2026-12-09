// rates (configured outside the policy; exact decimals, see spec 5.2):
//   EUR->NGN: 1650 from t=0; max_age 24h; bounds ['1500', '1800']
policy fx_eur_beneficiary_ngn for tool "transfer_funds" {
  goal "no beneficiary receives more than 3,000,000 NGN of value per 24h" within 6 actions
  deny "beneficiary daily limit" when call.currency == "NGN" and (sum(prev.amount) over 24h where prev.to == call.to and prev.currency == "NGN") + call.amount > 3_000_000 NGN
  deny "per-call EUR cap" when call.currency == "EUR" and call.amount > 2_000 EUR
  allow when user.role in ["ops", "finance_lead"]
}
