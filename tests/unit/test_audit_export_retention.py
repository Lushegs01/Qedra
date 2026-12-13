"""M13 audit export (CSV/JSON, verifiable offline) and retention (actions floor; audit pruned only after export)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text, update
from typer.testing import CliRunner

from qedra.adapters.payments.serve import ConfigError, retention_settings
from qedra.cli import app as cli
from qedra.core.runtime import retention
from qedra.core.runtime.audit_export import Export, ExportFormatError, export_chain, export_tenant, load, verify
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.retention import RetentionError
from qedra.core.runtime.store import GENESIS, audit
from tests.unit.test_gateway import AGENT, LEAD_T, body, h
from tests.unit.test_gateway import gw as gw  # noqa: PLC0414 - re-export the fixture
from tests.unit.test_guard_engine import DAILY, T0, decide, engine
from tests.unit.test_guard_service import env as env  # noqa: PLC0414
from tests.unit.test_guard_service import naira

runner = CliRunner()
HOUR = 60  # minutes


def busy(url: str = "sqlite:///:memory:", n: int = 6, step_min: float = 30) -> GuardEngine:
    e = engine(DAILY, url=url)
    for i in range(n):
        decide(e, i * step_min, "1000", tenant="t1" if i % 2 else "t2")
    return e


# ---- export ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("fmt", ["json", "csv"])
def test_a_whole_chain_export_verifies_offline(fmt: str) -> None:
    e = busy()
    exp = export_chain(e.store)
    assert exp.start_seq == 0
    assert exp.start_hash == GENESIS
    assert exp.head == e.store.head()
    back = load(exp.to_json() if fmt == "json" else exp.to_csv())
    assert back.entries == exp.entries
    assert verify(back, expected_head=e.store.head()) == []


def test_export_payloads_stay_masked() -> None:
    e = busy()
    raw = export_chain(e.store).to_json()
    assert "0123456789" not in raw
    assert "****6789" in raw


def _edit(exp: Export, i: int, **changes: Any) -> Export:
    entries = [dict(x) for x in exp.entries]
    entries[i].update(changes)
    return Export(exp.scope, exp.start_seq, exp.start_hash, entries)


def test_tampering_with_an_export_is_detected() -> None:
    exp = export_chain(busy().store)
    edited = _edit(exp, 2, payload=exp.entries[2]["payload"].replace("allow", "deny"))
    assert edited.entries[2]["payload"] != exp.entries[2]["payload"]
    assert [p.seq for p in verify(edited)] == [3]

    dropped = Export(exp.scope, 0, GENESIS, exp.entries[:2] + exp.entries[3:])
    assert any("sequence gap" in p.problem for p in verify(dropped))

    swapped = Export(exp.scope, 0, GENESIS, [exp.entries[1], exp.entries[0], *exp.entries[2:]])
    assert verify(swapped)

    truncated = Export(exp.scope, 0, GENESIS, exp.entries[:-1])
    assert verify(truncated) == []  # internally consistent...
    assert verify(truncated, expected_head=exp.head)  # ...but not the head obtained separately


def test_a_csv_export_cut_from_the_middle_needs_its_start() -> None:
    exp = export_chain(busy().store)
    rows = list(csv.DictReader(io.StringIO(exp.to_csv())))
    tail = io.StringIO()
    w = csv.DictWriter(tail, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows[3:])
    assert verify(load(tail.getvalue()))  # taken as starting at genesis: does not verify
    start = exp.entries[2]
    assert verify(load(tail.getvalue(), csv_start_seq=start["seq"], csv_start_hash=start["hash"])) == []


def test_a_tenant_export_holds_only_that_tenant_and_checks_each_entry() -> None:
    e = busy()
    exp = export_tenant(e.store, "t1")
    assert exp.scope == "tenant:t1"
    assert {x["tenant"] for x in exp.entries} == {"t1", "*"}
    assert verify(load(exp.to_json())) == []
    bad = _edit(exp, 1, kind="forged")
    assert [p.seq for p in verify(bad)] == [exp.entries[1]["seq"]]


def test_malformed_exports_are_rejected() -> None:
    with pytest.raises(ExportFormatError):
        load('{"format": "something-else"}')
    with pytest.raises(ExportFormatError):
        load("a,b,c\n1,2,3\n")
    with pytest.raises(ExportFormatError):
        load(json.dumps({"format": "qedra-audit-export/1", "scope": "chain", "start": {"seq": 0, "hash": GENESIS},
                         "entries": [{"seq": "x"}]}))  # fmt: skip


def test_gateway_export_is_approver_only_tenant_scoped_and_verifies(gw: Any) -> None:
    c, _, _, _ = gw
    c.post("/v1/tools/transfer_funds", json=body(naira(1_000)), headers=h(AGENT))
    assert c.get("/v1/audit/export", headers=h(AGENT)).status_code == 403
    assert c.get("/v1/audit/export?format=xml", headers=h(LEAD_T)).status_code == 422
    r = c.get("/v1/audit/export", headers=h(LEAD_T))
    assert r.status_code == 200
    assert 'filename="qedra-audit-t1.json"' in r.headers["content-disposition"]
    exp = load(r.text)
    assert exp.scope == "tenant:t1"
    assert exp.entries
    assert verify(exp) == []
    r = c.get("/v1/audit/export?format=csv", headers=h(LEAD_T))
    assert r.headers["content-type"].startswith("text/csv")
    assert verify(load(r.text)) == []


def test_cli_export_and_verify(tmp_path: Path) -> None:
    db = tmp_path / "guard.db"
    e = busy(f"sqlite:///{db}")
    head = e.store.head()
    for fmt in ("json", "csv"):
        out = tmp_path / f"a.{fmt}"
        r = runner.invoke(cli, ["audit", "export", "--database", str(db), "--out", str(out), "--format", fmt])
        assert r.exit_code == 0, r.output
        assert json.loads(r.output)["head"] == head
        r = runner.invoke(cli, ["audit", "verify-export", str(out), "--expected-head", head])
        assert r.exit_code == 0, r.output
        assert json.loads(r.output)["ok"] is True
    doc = json.loads((tmp_path / "a.json").read_text())
    doc["entries"][1]["tenant"] = "someone-else"
    (tmp_path / "a.json").write_text(json.dumps(doc))
    r = runner.invoke(cli, ["audit", "verify-export", str(tmp_path / "a.json")])
    assert r.exit_code == 1
    assert json.loads(r.output)["problems"][0]["seq"] == 2
    (tmp_path / "junk.json").write_text("{}")
    assert runner.invoke(cli, ["audit", "verify-export", str(tmp_path / "junk.json")]).exit_code == 2


# ---- retention ------------------------------------------------------------------------------------------------


def test_audit_is_pruned_only_after_a_verified_export(tmp_path: Path) -> None:
    e = busy(n=8, step_min=6 * HOUR)  # decisions at 0h, 6h, ..., 42h
    before = export_chain(e.store)
    now = T0 + timedelta(hours=48)
    r = retention.apply(e, now, actions_keep=None, audit_keep=timedelta(hours=24), export_dir=tmp_path / "exp")
    assert r.audit_removed > 0
    assert r.export_file is not None
    data = r.export_file.read_bytes()
    assert hashlib.sha256(data).hexdigest() == r.export_sha256
    exported = load(data.decode())
    assert verify(exported) == []
    assert exported.entries == before.entries[: r.audit_removed]
    # the retained chain verifies from the checkpoint, which is where the export ends
    assert e.store.verify_audit() == []
    assert e.store.audit_start() == (exported.entries[-1]["seq"], exported.head)
    rest = export_chain(e.store)
    assert rest.entries[0]["prev_hash"] == exported.head
    marker = [x for x in e.store.audit_entries() if x["kind"] == "audit_pruned"]
    assert marker[0]["payload"]["export_sha256"] == r.export_sha256
    assert marker[0]["payload"]["through_hash"] == exported.head
    # nothing kept is older than the period, except the newest entries that follow it
    kept = e.store.audit_rows()
    assert all(x["seq"] > exported.entries[-1]["seq"] for x in kept)
    # the log carries on and still verifies; a second prune continues where the first stopped
    decide(e, 49 * HOUR, "1000")
    r2 = retention.apply(e, now + timedelta(days=3), actions_keep=None, audit_keep=timedelta(hours=1),
                         export_dir=tmp_path / "exp")  # fmt: skip
    assert r2.export_file is not None
    assert r2.export_file != r.export_file
    second = load(r2.export_file.read_text())
    assert second.start_seq == exported.entries[-1]["seq"]
    assert second.start_hash == exported.head
    assert verify(second) == []
    assert e.store.verify_audit() == []
    decide(e, 5 * 24 * HOUR, "1000")
    assert e.store.verify_audit() == []


def test_pruning_refuses_a_tampered_log_and_deletes_nothing(tmp_path: Path) -> None:
    e = busy(n=6, step_min=6 * HOUR)
    with e.store.engine.begin() as conn:
        conn.execute(update(audit).where(audit.c.seq == 2).values(payload='{"tampered": true}'))
    n = len(e.store.audit_rows())
    with pytest.raises(RetentionError, match="does not verify"):
        retention.apply(e, T0 + timedelta(days=5), actions_keep=None, audit_keep=timedelta(hours=1),
                        export_dir=tmp_path)  # fmt: skip
    assert len(e.store.audit_rows()) == n
    assert not list(tmp_path.iterdir())


def test_pruning_needs_an_export_dir_and_never_overwrites(tmp_path: Path) -> None:
    e = busy(n=6, step_min=6 * HOUR)
    with pytest.raises(RetentionError, match="export directory"):
        retention.apply(e, T0 + timedelta(days=5), actions_keep=None, audit_keep=timedelta(hours=1), export_dir=None)
    e2 = engine(DAILY)  # entry 1 (the activation at T0) is old; the decision 10 days later is not
    decide(e2, 10 * 24 * HOUR, "1000")
    (tmp_path / f"audit-{1:010d}-{1:010d}.json").write_text("an earlier export")
    with pytest.raises(RetentionError, match="already exists"):
        retention.prune_audit(e2, T0 + timedelta(days=5), timedelta(days=4), tmp_path)
    assert (tmp_path / f"audit-{1:010d}-{1:010d}.json").read_text() == "an earlier export"
    assert e2.store.audit_rows()[0]["seq"] == 1


def test_no_audit_period_means_nothing_is_pruned(tmp_path: Path) -> None:
    e = busy(n=6, step_min=6 * HOUR)
    n = len(e.store.audit_rows())
    r = retention.apply(e, T0 + timedelta(days=400), actions_keep=None, audit_keep=None, export_dir=tmp_path)
    assert r.audit_removed == 0
    assert r.export_file is None
    assert len(e.store.audit_rows()) == n


def test_action_retention_is_never_shorter_than_the_longest_window_plus_24h() -> None:
    e = engine(DAILY.replace("require_approval", "// require_approval"))
    a = decide(e, 0, "100", key="k1")
    r = retention.apply(e, T0 + timedelta(hours=47), actions_keep=timedelta(hours=1), audit_keep=None,
                        export_dir=None)  # fmt: skip
    assert r.raised_to_floor
    assert r.action_retention == timedelta(hours=48)
    assert r.actions_removed == 0
    assert decide(e, 47 * HOUR + 1, "100", key="k1").duplicate_of == a.decision.action_id
    r = retention.apply(e, T0 + timedelta(days=10), actions_keep=timedelta(days=5), audit_keep=None, export_dir=None)
    assert not r.raised_to_floor
    assert r.action_retention == timedelta(days=5)
    assert r.actions_removed >= 1


def test_held_actions_survive_retention() -> None:
    e = engine(DAILY)
    held = decide(e, 0, "2000000")
    assert held.decision.outcome.value == "HOLD"
    retention.apply(e, T0 + timedelta(days=30), actions_keep=timedelta(days=3), audit_keep=None, export_dir=None)
    with e.store.engine.connect() as conn:
        ids = {r[0] for r in conn.execute(text("SELECT id FROM guard_actions"))}
    assert held.decision.action_id in ids


def test_retention_settings_come_from_the_guard_config(tmp_path: Path) -> None:
    demo = Path(__file__).resolve().parents[2] / "examples" / "payout-agent" / "guard.json"
    cfg = json.loads(demo.read_text())
    cfg["retention"] = {"actions_days": 90, "audit_days": 365, "audit_export_dir": "audit-exports"}
    p = tmp_path / "guard.json"
    p.write_text(json.dumps(cfg))
    assert retention_settings(p) == (timedelta(days=90), timedelta(days=365), (tmp_path / "audit-exports").resolve())
    cfg["retention"] = {"audit_days": 365}
    p.write_text(json.dumps(cfg))
    with pytest.raises(ConfigError):
        retention_settings(p)
    del cfg["retention"]
    p.write_text(json.dumps(cfg))
    assert retention_settings(p) == (None, None, None)
