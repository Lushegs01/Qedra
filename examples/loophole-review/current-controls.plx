// Sample Microfinance Ltd, written by hand from sop.md (goals: what the SOP requires) and controls.md (rules: what
// the payout system enforces today). Review it without any LLM:
//   qedra review --company "Sample Microfinance Ltd" --policy current-controls.plx --tools tools.json --overlay overlay.json
policy disbursements for tool "initiate_transfer" {
  goal "4.3 no beneficiary receives more than NGN 2,000,000 in 24h without finance lead approval" within 6 actions
    ensure (sum(prev.amount) over 24h where prev.account_number == call.account_number) + call.amount <= 2_000_000 NGN
  goal "4.4 no initiator disburses more than NGN 10,000,000 in 24h" within 12 actions
    ensure (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount <= 10_000_000 NGN
  goal "4.6 no initiator sends more than 10 disbursements in one hour" within 12 actions
    ensure (count(prev) over 1h where prev.actor == call.actor) < 10

  deny "4.1 above NGN 5,000,000" when call.amount > 5_000_000 NGN
  deny "4.5 beneficiary added less than 24h ago" when beneficiary(call.account_number).age < 24h
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  allow when user.role in ["loan_officer", "finance_lead"]
}
