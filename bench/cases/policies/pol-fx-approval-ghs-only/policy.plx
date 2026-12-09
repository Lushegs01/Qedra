// rates (configured outside the policy; exact decimals, see spec 5.2):
//   USD->GHS: 12.5 from t=0; max_age 24h; bounds ['11', '14']
policy fx_approval_ghs_only for tool "transfer_funds" {
  goal "no payout worth more than 100,000 GHS executes without finance-lead approval" within 1 actions
  require_approval("finance_lead") when call.currency == "GHS" and call.amount > 100_000 GHS
  allow when user.role in ["ops", "finance_lead"]
}
