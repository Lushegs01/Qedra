"""Draft lifecycle (M11): drafted → approved → activated, or rejected. No draft activates without approval.

- Only a ``valid`` draft (parsed, type-checked, analysed) can be approved; an ``invalid`` or ``failed`` one is kept for
  the record and can only be rejected.
- The approver needs the ``policy_editor`` role and must not be the person who requested the draft (maker-checker).
- A draft whose analysis found problems (contradictions, loopholes, a policy that allows nothing) needs the approver to
  acknowledge them explicitly (``accept_findings=True``); the acknowledgement is audit-logged.
- Activation re-parses and re-checks the stored text and requires its hash to match the approved one, so the policy
  that runs is byte-for-byte the one the approver read.
- Every transition is written to Guard's hash-chained audit log.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Column, Integer, MetaData, String, Table, Text, select, update

from qedra.core.drafting.model import DraftResult, DraftStatus
from qedra.core.models.context import UserFacts
from qedra.core.plx.types import CheckedPolicy
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.record import to_us
from qedra.report.policy import checked_policy

APPROVER_ROLE = "policy_editor"

_meta = MetaData()
drafts = Table(
    "policy_drafts",
    _meta,
    Column("draft_id", String, primary_key=True),
    Column("tool", String, nullable=False),
    Column("state", String, nullable=False),  # DraftState
    Column("draft_status", String, nullable=False),  # DraftStatus of the drafting run
    Column("text", Text, nullable=True),
    Column("sha256", String, nullable=True),
    Column("problems", Integer, nullable=False),
    Column("report", Text, nullable=True),  # PolicyReport JSON
    Column("notes", Text, nullable=False),  # JSON list
    Column("requested_by", String, nullable=False),
    Column("decided_by", String, nullable=True),
    Column("created_at_us", Integer, nullable=False),
)


class DraftState(StrEnum):
    DRAFTED = "drafted"
    APPROVED = "approved"
    REJECTED = "rejected"
    ACTIVATED = "activated"


class DraftRefusedError(ValueError):
    pass


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class DraftStore:
    def __init__(self, engine: GuardEngine, *, tools: Any, overlay: Any = None) -> None:
        self.engine = engine
        self.tools = tools
        self.overlay = overlay
        _meta.create_all(engine.store.engine)

    def _audit(self, conn: Any, now: datetime, kind: str, payload: dict[str, Any]) -> None:
        self.engine.store.append_audit(conn, "*", to_us(now), kind, payload)

    def _row(self, conn: Any, draft_id: str) -> Any:
        row = conn.execute(select(drafts).where(drafts.c.draft_id == draft_id)).mappings().first()
        if row is None:
            raise DraftRefusedError("no draft with that id")
        return row

    def submit(self, result: DraftResult, requested_by: str, now: datetime) -> str:
        """Record a drafting run. Returns its id. Never activates anything."""
        draft_id = str(uuid.uuid4())
        rep = result.report
        with self.engine.store.tx() as conn:
            conn.execute(
                drafts.insert().values(
                    draft_id=draft_id,
                    tool=result.tool,
                    state=DraftState.DRAFTED.value,
                    draft_status=result.status.value,
                    text=result.text,
                    sha256=_sha(result.text) if result.text is not None else None,
                    problems=rep.problems if rep is not None else 0,
                    report=rep.to_json() if rep is not None else None,
                    notes=json.dumps(result.notes),
                    requested_by=requested_by,
                    created_at_us=to_us(now),
                )
            )
            self._audit(conn, now, "policy_draft_submitted", {
                "draft_id": draft_id, "tool": result.tool, "status": result.status.value,
                "sha256": _sha(result.text) if result.text else None, "requested_by": requested_by,
                "problems": rep.problems if rep is not None else None, "cost_usd": str(result.cost_usd),
            })  # fmt: skip
        return draft_id

    def get(self, draft_id: str) -> dict[str, Any]:
        with self.engine.store.tx() as conn:
            return dict(self._row(conn, draft_id))

    def all(self) -> list[dict[str, Any]]:
        """Every draft, newest first, without the full analysis report."""
        cols = [c for c in drafts.c if c.name != "report"]
        with self.engine.store.tx() as conn:
            rows = conn.execute(select(*cols).order_by(drafts.c.created_at_us.desc())).mappings().all()
        return [dict(r) for r in rows]

    def reactivate(self, now: datetime) -> list[str]:
        """On Guard start-up: activate every ``activated`` draft again, oldest first (so the newest wins per tool).

        Each is re-checked against its hash and the current schema; one that no longer checks is skipped and the
        start-up fails, rather than Guard running without a policy the owner believes is active."""
        with self.engine.store.tx() as conn:
            rows = (
                conn.execute(
                    select(drafts).where(drafts.c.state == DraftState.ACTIVATED.value).order_by(drafts.c.created_at_us)
                )
                .mappings()
                .all()
            )
        done: list[str] = []
        for row in rows:
            text = row["text"]
            if text is None or _sha(text) != row["sha256"]:
                raise DraftRefusedError(f"activated draft {row['draft_id']}: text does not match its approved hash")
            self.engine.activate(checked_policy(text, tools=self.tools, overlay=self.overlay), now)
            done.append(row["draft_id"])
        return done

    def approve(self, draft_id: str, approver: UserFacts, now: datetime, *, accept_findings: bool = False) -> None:
        if APPROVER_ROLE not in approver.roles:
            raise DraftRefusedError(f"approving a policy draft needs the {APPROVER_ROLE} role")
        with self.engine.store.tx() as conn:
            row = self._row(conn, draft_id)
            if row["state"] != DraftState.DRAFTED.value:
                raise DraftRefusedError(f"the draft is {row['state']}, not awaiting approval")
            if row["draft_status"] != DraftStatus.VALID.value:
                raise DraftRefusedError(f"the draft is {row['draft_status']}; only a valid draft can be approved")
            if approver.id == row["requested_by"]:
                raise DraftRefusedError("the person who requested the draft cannot approve it (maker-checker)")
            if row["problems"] and not accept_findings:
                raise DraftRefusedError(
                    f"the analysis reported {row['problems']} problem(s); fix the draft or approve with "
                    "accept_findings=True to acknowledge them"
                )
            conn.execute(
                update(drafts)
                .where(drafts.c.draft_id == draft_id)
                .values(state=DraftState.APPROVED.value, decided_by=approver.id)
            )
            self._audit(conn, now, "policy_draft_approved", {
                "draft_id": draft_id, "sha256": row["sha256"], "approver": approver.id,
                "accepted_findings": row["problems"] if accept_findings else 0,
            })  # fmt: skip

    def reject(self, draft_id: str, by: UserFacts, now: datetime, reason: str) -> None:
        with self.engine.store.tx() as conn:
            row = self._row(conn, draft_id)
            if row["state"] not in {DraftState.DRAFTED.value, DraftState.APPROVED.value}:
                raise DraftRefusedError(f"the draft is {row['state']}")
            conn.execute(
                update(drafts)
                .where(drafts.c.draft_id == draft_id)
                .values(state=DraftState.REJECTED.value, decided_by=by.id)
            )
            self._audit(conn, now, "policy_draft_rejected", {"draft_id": draft_id, "by": by.id, "reason": reason})

    def activate(self, draft_id: str, now: datetime) -> CheckedPolicy:
        """Activate an approved draft. Refused for any other state, or if the text no longer matches its hash."""
        with self.engine.store.tx() as conn:
            row = self._row(conn, draft_id)
        if row["state"] != DraftState.APPROVED.value:
            raise DraftRefusedError(f"the draft is {row['state']}; only an approved draft can be activated")
        text = row["text"]
        if text is None or _sha(text) != row["sha256"]:
            raise DraftRefusedError("the stored draft text does not match the approved hash")
        cp = checked_policy(text, tools=self.tools, overlay=self.overlay)  # re-check: never trust stored state alone
        with self.engine.store.tx() as conn:  # claim the draft first, so two activations cannot both run
            res = conn.execute(
                update(drafts)
                .where(drafts.c.draft_id == draft_id, drafts.c.state == DraftState.APPROVED.value)
                .values(state=DraftState.ACTIVATED.value)
            )
            if res.rowcount != 1:
                raise DraftRefusedError("the draft changed state while it was being activated")
        try:
            self.engine.activate(cp, now)
        except Exception:
            with self.engine.store.tx() as conn:
                conn.execute(
                    update(drafts).where(drafts.c.draft_id == draft_id).values(state=DraftState.APPROVED.value)
                )
            raise
        with self.engine.store.tx() as conn:
            self._audit(conn, now, "policy_draft_activated", {"draft_id": draft_id, "sha256": row["sha256"]})
        return cp
