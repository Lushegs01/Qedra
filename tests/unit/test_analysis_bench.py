"""M4 gate on the dev policy split (spec section 10): the analyser against the frozen benchmark.

Only the dev split is read here; held-out cases are never opened before M12.
"""

from __future__ import annotations

from qedra.bench.analysis_check import CASE_BUDGET_S, run, summarise


def test_m4_gate_on_the_dev_policy_split() -> None:
    results = run()
    s = summarise(results)
    assert s["problems"] == [], s["problems"]
    found, seeded = (int(x) for x in s["loophole_recall"].split("/"))
    assert seeded > 0
    assert found / seeded >= 0.8, s  # target from the gate; the run itself records the exact figure
    # every reported loophole replays through the runtime and breaks the goal by the independent reference too
    assert s["loopholes_replayed"] == s["loopholes_reported"] == s["loopholes_reference_confirms"]
    assert s["fx_round_trips"] >= 1  # a currency-conversion loophole agrees with the runtime to the minor unit
    ok, total = (int(x) for x in s["contradictions_ok"].split("/"))
    assert total > 0
    assert ok == total  # every seeded contradiction found; the one longer than N reported as sequence_bound
    expected = {c["expected"] for r in results for c in r.contradictions}
    assert "sequence_bound" in expected
    assert s["unexpected_contradictions"] == []
    assert all(r.elapsed_s < CASE_BUDGET_S for r in results)  # analysis terminates on every policy
