// allowlist payroll: acct-1, acct-2
policy contra_trusted_repeat_long for tool "transfer_funds" {
  deny "velocity" when (count(prev) over 24h where prev.actor == call.actor) >= 10
  allow when (count(prev) over 24h where prev.actor == call.actor) >= 10 and call.to in allowlist("payroll")
  allow when user.role in ["ops", "finance_lead"]
}
