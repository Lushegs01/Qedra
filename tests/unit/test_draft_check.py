"""M11 harness mechanics: seeded mutations touch exactly one rule line and never a goal."""

from __future__ import annotations

import difflib

from qedra.bench.draft_check import CASES, base_draft, mutants
from qedra.bench.schema import Corpus
from qedra.bench.split import select


def test_every_mutant_changes_one_rule_line_and_no_goal() -> None:
    total = 0
    for cid in select(Corpus.POLICIES, "dev"):
        loaded = base_draft(CASES / cid)
        if loaded is None:
            continue
        _, _, src = loaded
        for m in mutants(cid, src):
            total += 1
            diff = [d for d in difflib.ndiff(src.splitlines(), m.source.splitlines()) if d[:1] in "+-"]
            removed = [d for d in diff if d.startswith("-")]
            assert len(removed) == 1, (cid, m.operator, diff)
            assert removed[0][2:].lstrip().startswith(("deny", "require_approval")), (cid, m.operator)
            assert all("goal " not in d for d in diff), (cid, m.operator)
    assert total >= 50


def test_operators_do_what_they_say() -> None:
    src = (
        'policy p for tool "t" {\n'
        '  goal "g" within 4 actions ensure call.amount <= 5_000_000 NGN\n'
        '  deny "cap" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount >= 5_000_000 NGN\n'
        "  allow when true\n}\n"
    )
    by_op = {m.operator: m.source.splitlines()[2] for m in mutants("x", src)}
    assert "50_000_000 NGN" in by_op["threshold_x10"]
    assert "over 1h" in by_op["window_24h_to_1h"]
    assert "+ call.amount" not in by_op["drop_current_call"]
    assert "prev.to == call.to" in by_op["rekey_aggregate"]
    assert " > 5_000_000" in by_op["relax_boundary"]
    assert by_op["delete_rule"] == ""  # the rule line is emptied
