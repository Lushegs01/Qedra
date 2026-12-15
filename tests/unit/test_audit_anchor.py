"""External audit anchors (M13, SECURITY_REVIEW #21): a consistent rewrite of the whole chain, a truncation and
a tampered anchor file are all detected; anchors survive retention pruning."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, update
from typer.testing import CliRunner

from qedra.cli import app as cli
from qedra.core.runtime import retention
from qedra.core.runtime.anchor import AnchorFileError, check_anchors, load_anchors, record_anchor
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import audit, entry_hash
from tests.unit.test_audit_export_retention import HOUR, busy
from tests.unit.test_guard_engine import T0, decide

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def rewrite_whole_chain(e: GuardEngine, seq: int, new_kind: str) -> None:
    """What someone with write access to the database could do: change one entry and re-hash everything after it,
    so the chain itself verifies."""
    rows = e.store.audit_rows()
    prev = e.store.audit_start()[1]
    with e.store.engine.begin() as conn:
        for r in rows:
            kind = new_kind if r["seq"] == seq else r["kind"]
            h = entry_hash(r["seq"], r["at_us"], r["tenant"], kind, r["payload"], prev)
            conn.execute(update(audit).where(audit.c.seq == r["seq"]).values(kind=kind, prev_hash=prev, hash=h))
            prev = h


def test_a_consistent_rewrite_passes_the_chain_check_but_not_the_anchors(tmp_path: Path) -> None:
    e = busy(n=4)
    f = tmp_path / "anchors.jsonl"
    record_anchor(e.store, f, NOW)
    decide(e, 200, "1000")
    record_anchor(e.store, f, NOW + timedelta(hours=1))
    assert check_anchors(e.store, f).ok
    rewrite_whole_chain(e, 2, "edited")
    assert e.store.verify_audit() == []  # the chain alone cannot see it
    res = check_anchors(e.store, f)
    assert not res.ok
    assert all("rewritten" in p.problem for p in res.problems)
    assert len(res.problems) == 2


def test_truncation_is_detected(tmp_path: Path) -> None:
    e = busy(n=4)
    f = tmp_path / "anchors.jsonl"
    a, _ = record_anchor(e.store, f, NOW)
    with e.store.engine.begin() as conn:
        conn.execute(delete(audit).where(audit.c.seq >= a.seq - 1))
    res = check_anchors(e.store, f)
    assert [p.problem for p in res.problems] == ["anchored entry is no longer in the database (truncated?)"]


def test_an_unchanged_head_is_not_anchored_twice(tmp_path: Path) -> None:
    e = busy(n=2)
    f = tmp_path / "anchors.jsonl"
    _, wrote1 = record_anchor(e.store, f, NOW)
    _, wrote2 = record_anchor(e.store, f, NOW + timedelta(minutes=5))
    assert (wrote1, wrote2) == (True, False)
    assert len(load_anchors(f)) == 1


@pytest.mark.parametrize("tamper", ["edit", "remove", "garbage"])
def test_a_tampered_anchor_file_is_detected_and_never_extended(tmp_path: Path, tamper: str) -> None:
    e = busy(n=2)
    f = tmp_path / "anchors.jsonl"
    for i in range(3):
        decide(e, 100 + i, "1000")
        record_anchor(e.store, f, NOW + timedelta(minutes=i))
    lines = f.read_text().splitlines()
    if tamper == "edit":
        d = json.loads(lines[1])
        d["hash"] = "f" * 64
        lines[1] = json.dumps(d, sort_keys=True)
    elif tamper == "remove":
        del lines[1]
    else:
        lines[1] = "not json"
    f.write_text("\n".join(lines) + "\n")
    if tamper == "garbage":
        with pytest.raises(AnchorFileError):
            check_anchors(e.store, f)
    else:
        assert not check_anchors(e.store, f).ok
    decide(e, 300, "1000")
    with pytest.raises(AnchorFileError):
        record_anchor(e.store, f, NOW + timedelta(hours=2))


def test_anchors_survive_retention_pruning(tmp_path: Path) -> None:
    e = busy(n=8, step_min=6 * HOUR)
    f = tmp_path / "anchors.jsonl"
    record_anchor(e.store, f, NOW)  # head at the 8th decision's entry
    r = retention.apply(e, T0 + timedelta(hours=48), actions_keep=None, audit_keep=timedelta(hours=24),
                        export_dir=tmp_path / "exp")  # fmt: skip
    assert r.audit_removed > 0
    decide(e, 49 * HOUR, "1000")
    record_anchor(e.store, f, NOW + timedelta(hours=1))
    res = check_anchors(e.store, f)
    assert res.ok, res.problems
    assert res.checked == 2
    # pruning everything the first anchor covered leaves it pruned, still not a problem
    retention.apply(e, T0 + timedelta(days=10), actions_keep=None, audit_keep=timedelta(hours=1),
                    export_dir=tmp_path / "exp")  # fmt: skip
    decide(e, 11 * 24 * HOUR, "1000")
    res = check_anchors(e.store, f)
    assert res.ok, res.problems
    assert (res.pruned, res.checked) == (1, 1)


def test_cli_anchor_and_check(tmp_path: Path) -> None:
    db = tmp_path / "guard.db"
    e = busy(url=f"sqlite:///{db}", n=3)
    f = tmp_path / "anchors" / "audit.jsonl"
    out = CliRunner().invoke(cli, ["audit", "anchor", "--database", str(db), "--file", str(f)])
    assert out.exit_code == 0, out.output
    assert json.loads(out.output)["written"] is True
    ok = CliRunner().invoke(cli, ["audit", "check-anchors", "--database", str(db), "--file", str(f)])
    assert ok.exit_code == 0, ok.output
    assert json.loads(ok.output)["ok"] is True
    rewrite_whole_chain(e, 1, "edited")
    bad = CliRunner().invoke(cli, ["audit", "check-anchors", "--database", str(db), "--file", str(f)])
    assert bad.exit_code == 1
    assert json.loads(bad.output)["ok"] is False
