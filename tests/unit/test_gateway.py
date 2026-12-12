"""M7 HTTP gateway: identity from tokens only, status codes, approvals inbox, release once, fail closed."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qedra.adapters.payments.gateway import Principal, Role, create_app
from qedra.adapters.payments.guard import Caller, GuardService
from qedra.adapters.payments.mock_bank import Fault, MockBank
from qedra.adapters.payments.provider import TransferRequest
from qedra.core.models.context import UserFacts
from qedra.core.models.money import Money
from tests.unit.test_guard_service import CALLER, LEAD, NEW, OLD, OPS, naira
from tests.unit.test_guard_service import env as env  # noqa: PLC0414 - re-export the fixture

AGENT, LEAD_T, OPS_T, OTHER_AGENT = "tok-agent", "tok-lead", "tok-ops", "tok-agent-2"


@pytest.fixture
def gw(env: Any) -> tuple[TestClient, GuardService, MockBank, Any]:
    svc, bank, _, clock = env

    def transfer(args: dict[str, Any]) -> Any:
        r = bank.initiate_transfer(
            TransferRequest(args["reference"], Money.from_minor(args["amount"], "NGN"), args["to"], "044")
        )
        return {"provider_id": r.provider_id, "state": r.state.value}

    tokens = {
        AGENT: Principal(Role.AGENT, caller=CALLER),
        OTHER_AGENT: Principal(Role.AGENT, caller=Caller(tenant="t1", agent_id="other-agent", user=OPS)),
        LEAD_T: Principal(Role.APPROVER, approver=LEAD, tenant="t1"),
        OPS_T: Principal(Role.APPROVER, approver=UserFacts(id="u-ops2", roles=frozenset({"ops"})), tenant="t1"),
    }
    app = create_app(svc, tokens, {"transfer_funds": transfer})
    return TestClient(app, raise_server_exceptions=False), svc, bank, clock


def h(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def body(amount: int, to: str = OLD, ref: str = "r1") -> dict[str, Any]:
    return {"arguments": {"amount": amount, "to": to, "reference": ref}}


def test_allowed_call_is_executed(gw: Any) -> None:
    c, _, bank, _ = gw
    r = c.post("/v1/tools/transfer_funds", json=body(naira(1_000)), headers=h(AGENT))
    assert r.status_code == 200
    assert r.json()["verdict"] == "allow"
    assert r.json()["result"]["provider_id"].startswith("mb_")
    assert len(bank.executed()) == 1


def test_check_endpoint_decides_without_executing(gw: Any) -> None:
    c, _, bank, _ = gw
    r = c.post("/v1/check", json={"tool": "transfer_funds", **body(naira(1_000))}, headers=h(AGENT))
    assert (r.status_code, r.json()["verdict"]) == (200, "allow")
    assert bank.executed() == []


@pytest.mark.parametrize(("amount", "to"), [(naira(6_000_000), OLD), (naira(10), NEW)])
def test_denied_call_is_403_and_not_executed(gw: Any, amount: int, to: str) -> None:
    c, _, bank, _ = gw
    r = c.post("/v1/tools/transfer_funds", json=body(amount, to), headers=h(AGENT))
    assert r.status_code == 403
    assert r.json()["verdict"] == "deny"
    assert bank.executed() == []


def test_hold_approve_release_once(gw: Any) -> None:
    c, _, bank, clock = gw
    r = c.post("/v1/tools/transfer_funds", json=body(naira(2_000_000), ref="big"), headers=h(AGENT))
    assert r.status_code == 202
    aid = r.json()["action_id"]
    assert r.json()["required_roles"] == ["finance_lead"]
    assert c.post(f"/v1/held/{aid}/release", headers=h(AGENT)).status_code == 409  # not approved yet
    inbox = c.get("/v1/held", headers=h(LEAD_T)).json()
    assert [x["action_id"] for x in inbox] == [aid]
    assert c.post(f"/v1/held/{aid}/approve", headers=h(OPS_T)).status_code == 409  # wrong role
    clock.now += timedelta(minutes=2)
    ok = c.post(f"/v1/held/{aid}/approve", headers=h(LEAD_T))
    assert (ok.status_code, ok.json()["verdict"]) == (200, "allow")
    assert c.post(f"/v1/held/{aid}/release", headers=h(OTHER_AGENT)).status_code == 409  # not its call
    rel = c.post(f"/v1/held/{aid}/release", headers=h(AGENT))
    assert rel.status_code == 200
    assert rel.json()["result"]["state"] == "pending"
    assert c.post(f"/v1/held/{aid}/release", headers=h(AGENT)).status_code == 409
    assert [x.reference for x in bank.executed()] == ["big"]


def test_identity_comes_only_from_the_token(gw: Any) -> None:
    c, _, bank, _ = gw
    assert c.post("/v1/tools/transfer_funds", json=body(naira(10))).status_code == 401
    assert c.post("/v1/tools/transfer_funds", json=body(naira(10)), headers=h("forged")).status_code == 401
    # an approver token cannot propose calls, and an agent token cannot approve
    assert c.post("/v1/tools/transfer_funds", json=body(naira(10)), headers=h(LEAD_T)).status_code == 403
    assert c.get("/v1/held", headers=h(AGENT)).status_code == 403
    # a body claiming a role or identity is refused outright (extra fields are forbidden)
    smuggled = {**body(naira(2_000_000)), "user": {"role": "finance_lead"}, "approved": True}
    r = c.post("/v1/tools/transfer_funds", json=smuggled, headers=h(AGENT))
    assert r.status_code == 422
    assert bank.executed() == []


def test_duplicate_retry_is_409_and_not_executed(gw: Any) -> None:
    c, _, bank, _ = gw
    assert c.post("/v1/tools/transfer_funds", json=body(naira(10), ref="d"), headers=h(AGENT)).status_code == 200
    r = c.post("/v1/tools/transfer_funds", json=body(naira(10), ref="d"), headers=h(AGENT))
    assert r.status_code == 409
    assert r.json()["duplicate_of"]
    assert len(bank.executed()) == 1


def test_tool_failure_is_502_and_recorded(gw: Any) -> None:
    c, svc, bank, _ = gw
    bank.inject(Fault.REJECT)
    r = c.post("/v1/tools/transfer_funds", json=body(naira(10), ref="x"), headers=h(AGENT))
    assert r.status_code == 502
    assert r.json()["verdict"] == "deny"
    assert svc.engine.store.audit_entries()[-1]["payload"]["ok"] is False


def test_internal_error_answers_deny(gw: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c, svc, bank, _ = gw

    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(svc, "check", boom)
    r = c.post("/v1/tools/transfer_funds", json=body(naira(10)), headers=h(AGENT))
    assert r.status_code == 500
    assert r.json() == {"verdict": "deny", "reason": "gateway_error"}
    assert bank.executed() == []


def test_unregistered_tool_is_refused(gw: Any) -> None:
    c, _, _, _ = gw
    assert c.post("/v1/tools/delete_everything", json={"arguments": {}}, headers=h(AGENT)).status_code == 404


def test_float_amount_is_denied(gw: Any) -> None:
    c, _, bank, _ = gw
    r = c.post("/v1/tools/transfer_funds", json=body(1000.5), headers=h(AGENT))  # type: ignore[arg-type]
    assert r.status_code == 403
    assert bank.executed() == []


def test_claim_hands_back_arguments_once_and_execution_is_reported(gw: Any) -> None:
    c, svc, bank, clock = gw
    r = c.post("/v1/check", json={"tool": "transfer_funds", **body(naira(2_000_000), ref="m")}, headers=h(AGENT))
    aid = r.json()["action_id"]
    assert r.status_code == 202
    clock.now += timedelta(minutes=1)
    assert c.post(f"/v1/held/{aid}/approve", headers=h(LEAD_T)).status_code == 200
    cl = c.post(f"/v1/held/{aid}/claim", headers=h(AGENT))
    assert cl.status_code == 200
    assert cl.json()["arguments"] == {"amount": naira(2_000_000), "to": OLD, "reference": "m"}
    assert c.post(f"/v1/held/{aid}/claim", headers=h(AGENT)).status_code == 409
    assert bank.executed() == []  # claiming executes nothing: the proxy forwards the call itself
    rep = c.post(f"/v1/actions/{aid}/executed", json={"ok": True}, headers=h(AGENT))
    assert rep.status_code == 200
    assert svc.engine.store.audit_entries()[-1]["payload"] == {"action_id": aid, "ok": True, "detail": ""}


def test_audit_feed_is_approver_only_and_tenant_scoped(gw: Any) -> None:
    c, _, _, _ = gw
    c.post("/v1/tools/transfer_funds", json=body(naira(1_000)), headers=h(AGENT))
    assert c.get("/v1/audit", headers=h(AGENT)).status_code == 403
    entries = c.get("/v1/audit", headers=h(LEAD_T)).json()
    decisions = [e for e in entries if e["kind"] == "decision"]
    assert decisions
    assert all(e["tenant"] in {"t1", "*"} for e in entries)
    after = entries[-1]["seq"]
    assert c.get(f"/v1/audit?after={after}", headers=h(LEAD_T)).json() == []


def test_audit_verify_reports_an_intact_chain_then_tampering(gw: Any) -> None:
    c, svc, _, _ = gw
    c.post("/v1/tools/transfer_funds", json=body(naira(1_000)), headers=h(AGENT))
    ok = c.get("/v1/audit/verify", headers=h(LEAD_T)).json()
    assert ok["ok"] is True
    assert ok["problems"] == []
    from sqlalchemy import update  # noqa: PLC0415

    from qedra.core.runtime.store import audit  # noqa: PLC0415

    with svc.engine.store.engine.begin() as conn:
        conn.execute(update(audit).where(audit.c.seq == 2).values(payload='{"tampered": true}'))
    bad = c.get("/v1/audit/verify", headers=h(LEAD_T)).json()
    assert bad["ok"] is False
    assert any(p["seq"] == 2 for p in bad["problems"])


def test_bulk_approve_is_approver_only_and_re_decides_each(gw: Any) -> None:
    c, svc, _, _ = gw
    ids = []
    for i in range(2):
        r = c.post("/v1/tools/transfer_funds", json=body(naira(2_000_000), ref=f"bulk{i}"), headers=h(AGENT))
        assert r.status_code == 202
        ids.append(r.json()["action_id"])
    req = {"action_ids": [ids[1], ids[0]]}
    assert c.post("/v1/held/approve-bulk", json=req, headers=h(AGENT)).status_code == 403
    assert c.post("/v1/held/approve-bulk", json={"action_ids": []}, headers=h(LEAD_T)).status_code == 422
    assert c.post("/v1/held/approve-bulk", json={"action_ids": ["x"] * 201}, headers=h(LEAD_T)).status_code == 422
    r = c.post("/v1/held/approve-bulk", json=req, headers=h(LEAD_T))
    assert r.status_code == 200
    res = r.json()["results"]
    assert [x["action_id"] for x in res] == ids  # submission order
    assert all(x["approved"] and x["verdict"] == "allow" for x in res)
    assert svc.held("t1") == []
    for aid in ids:
        assert c.post(f"/v1/held/{aid}/release", headers=h(AGENT)).status_code == 200
