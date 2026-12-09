// rates (configured outside the policy; exact decimals, see spec 5.2):
//   USD->NGN: 1500 from t=0; max_age 24h; bounds ['1400', '1600']
policy fx_per_call_cap_ngn_only for tool "transfer_funds" {
  goal "no single payout is worth more than 5,000,000 NGN" within 1 actions
  deny "per-call cap" when call.currency == "NGN" and call.amount > 5_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
