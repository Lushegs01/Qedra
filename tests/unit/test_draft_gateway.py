"""M11: drafts are approved and activated only through Guard's gateway, by a policy_editor who did not request them,
and an activated draft survives a Guard restart. Uses the payout-agent demo's schema and a file database."""

from __future__ import annotations

import json
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qedra.adapters.payments.serve import build
from qedra.core.drafting.model import DraftResult, DraftStatus
from qedra.core.drafting.store import DraftStore

DEMO = Path(__file__).resolve().parents[2] / "examples" / "payout-agent"
# A stricter cap than the demo's configured fixed.plx (5,000,000 NGN): 2,000,000 NGN.
DRAFT = (
    (DEMO / "fixed.plx")
    .read_text()
    .replace(
        'deny "over hard cap" when call.amount_kobo > 5_000_000 NGN',
        'deny "over hard cap" when call.amount_kobo > 2_000_000 NGN',
    )
)
ENV = {"QEDRA_AGENT_TOKEN": "agent-tok", "QEDRA_LEAD_TOKEN": "lead-tok", "ED1": "editor-1", "ED2": "editor-2"}
AUTH = {k: {"Authorization": f"Bearer {v}"} for k, v in ENV.items()}


@pytest.fixture
def config(tmp_path: Path) -> Path:
    for f in ("tools.json", "overlay.json", "fixed.plx"):
        shutil.copy(DEMO / f, tmp_path / f)
    cfg = json.loads((DEMO / "guard.json").read_text())
    cfg["database"] = f"sqlite:///{tmp_path / 'guard.db'}"
    cfg["principals"] += [
        {"token_env": "ED1", "role": "approver", "tenant": "demo",
         "approver": {"id": "u-editor-1", "roles": ["policy_editor"]}},
        {"token_env": "ED2", "role": "approver", "tenant": "demo",
         "approver": {"id": "u-editor-2", "roles": ["policy_editor"]}},
    ]  # fmt: skip
    (tmp_path / "guard.json").write_text(json.dumps(cfg))
    return tmp_path / "guard.json"


def submit(config: Path, text: str, requested_by: str = "u-editor-1") -> str:
    from qedra.core.runtime.engine import GuardEngine  # noqa: PLC0415
    from qedra.core.runtime.store import Store, make_engine  # noqa: PLC0415
    from qedra.report.policy import checked_policy  # noqa: PLC0415

    base = config.parent
    tools, overlay = json.loads((base / "tools.json").read_text()), json.loads((base / "overlay.json").read_text())
    cfg = json.loads(config.read_text())
    cp = checked_policy(text, tools=tools, overlay=overlay)
    res = DraftResult(DraftStatus.VALID, "transfer_funds", text, cp, None, [])
    store = DraftStore(GuardEngine(Store(make_engine(cfg["database"]))), tools=tools, overlay=overlay)
    return store.submit(res, requested_by=requested_by, now=datetime.now(UTC))


def check(client: TestClient, kobo: int) -> dict[str, Any]:
    args = {"amount_kobo": kobo, "to": "0123456789", "reference": uuid.uuid4().hex}
    body = {"tool": "transfer_funds", "arguments": args}
    r = client.post("/v1/check", json=body, headers=AUTH["QEDRA_AGENT_TOKEN"])
    return dict(r.json())


def test_draft_is_approved_and_activated_only_through_policy_editors(config: Path) -> None:
    d = submit(config, DRAFT)
    app, _ = build(config, ENV)
    c = TestClient(app)
    assert "over hard cap" not in str(check(c, 300_000_000))  # 3M: held under the configured policy, not denied

    assert c.post(f"/v1/drafts/{d}/activate", headers=AUTH["ED2"]).status_code == 409  # not approved yet
    assert c.post(f"/v1/drafts/{d}/approve", json={}, headers=AUTH["QEDRA_LEAD_TOKEN"]).status_code == 409  # no role
    assert c.post(f"/v1/drafts/{d}/approve", json={}, headers=AUTH["ED1"]).status_code == 409  # requested it
    assert c.post(f"/v1/drafts/{d}/approve", json={}, headers=AUTH["QEDRA_AGENT_TOKEN"]).status_code == 403
    assert c.get("/v1/drafts", headers=AUTH["ED2"]).json()[0]["state"] == "drafted"

    assert c.post(f"/v1/drafts/{d}/approve", json={}, headers=AUTH["ED2"]).status_code == 200
    assert c.post(f"/v1/drafts/{d}/activate", headers=AUTH["QEDRA_LEAD_TOKEN"]).status_code == 403
    r = c.post(f"/v1/drafts/{d}/activate", headers=AUTH["ED2"])
    assert r.status_code == 200, r.text
    assert check(c, 300_000_000)["reason"] == "over hard cap"  # the approved draft now decides
    assert c.post(f"/v1/drafts/{d}/activate", headers=AUTH["ED2"]).status_code == 409  # once only
    assert c.get("/v1/audit/verify", headers=AUTH["QEDRA_LEAD_TOKEN"]).json()["ok"] is True


def test_activated_draft_is_reloaded_after_restart_and_an_unapproved_one_is_not(config: Path) -> None:
    d = submit(config, DRAFT)
    app, _ = build(config, ENV)
    c = TestClient(app)
    c.post(f"/v1/drafts/{d}/approve", json={}, headers=AUTH["ED2"])
    c.post(f"/v1/drafts/{d}/activate", headers=AUTH["ED2"])
    loose = DRAFT.replace("2_000_000 NGN", "4_000_000_000 NGN")
    submit(config, loose)  # submitted, never approved

    app2, _ = build(config, ENV)  # restart
    assert check(TestClient(app2), 300_000_000)["reason"] == "over hard cap"


def test_tampered_activated_draft_stops_start_up(config: Path) -> None:
    from sqlalchemy import create_engine, update  # noqa: PLC0415

    from qedra.core.drafting.store import drafts  # noqa: PLC0415

    d = submit(config, DRAFT)
    app, _ = build(config, ENV)
    c = TestClient(app)
    c.post(f"/v1/drafts/{d}/approve", json={}, headers=AUTH["ED2"])
    c.post(f"/v1/drafts/{d}/activate", headers=AUTH["ED2"])
    eng = create_engine(json.loads(config.read_text())["database"])
    with eng.begin() as conn:
        conn.execute(update(drafts).values(text=DRAFT.replace("2_000_000", "9_000_000")))
    with pytest.raises(ValueError, match="approved hash"):
        build(config, ENV)
