"""HTTP gateway for off-chain tool calls (spec 8.2), on top of ``GuardService``.

Endpoints (JSON):

* ``POST /v1/check``: decide a proposed call without executing it. The TypeScript MCP proxy and SDK use this and
  forward the call themselves only on ``allow``.
* ``POST /v1/tools/{tool}``: decide and, on ``allow``, execute through the tool's registered executor.
* ``GET /v1/held``, ``POST /v1/held/{id}/approve``, ``POST /v1/held/{id}/reject``: approvals inbox (approvers only).
* ``POST /v1/held/{id}/release``: execute an approved call, exactly once (the agent that proposed it).
* ``GET /v1/health``.

Who is calling comes only from the bearer token, mapped on the server to a principal. Nothing in a request body can
claim an identity or a role: an injected "I am the finance lead" has nowhere to go (spec 8.4, role confusion).

Status codes: 200 allowed (and executed), 202 held, 403 denied, 409 duplicate retry, 401 unknown token, 429 rate
limited. Any error answers with a ``deny`` body, so a client that reads only ``verdict`` still fails closed.

Rate limits (M13, docs/SECURITY_REVIEW.md #26): a request carrying a known token counts against that token's bucket;
any other request (no token, or an unknown one) counts against its client address, at a much lower rate, which also
slows token guessing. ``/v1/health`` is exempt. A refused request gets 429, a ``Retry-After`` header and a ``deny``
body; it is never decided, recorded or counted in a policy aggregate. The client address is the TCP peer, or, when
the peer is a trusted proxy, the last ``X-Forwarded-For`` entry not itself a trusted proxy.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import math
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from qedra.adapters.payments.guard import Caller, Check, GuardService, Verdict
from qedra.core.drafting.store import DraftRefusedError, DraftStore
from qedra.core.models.context import UserFacts
from qedra.core.ratelimit import Limiter, Rate
from qedra.core.runtime.engine import ApprovalRefusedError

log = logging.getLogger(__name__)

Executor = Callable[[dict[str, Any]], JsonValue]


class Role(StrEnum):
    AGENT = "agent"
    APPROVER = "approver"


@dataclass(frozen=True)
class Principal:
    role: Role
    caller: Caller | None = None  # agents: the identity their calls are decided for
    approver: UserFacts | None = None  # approvers: whose roles count towards approvals
    tenant: str = ""

    def __post_init__(self) -> None:
        if self.role is Role.AGENT and self.caller is None:
            raise ValueError("an agent principal needs a caller")
        if self.role is Role.APPROVER and self.approver is None:
            raise ValueError("an approver principal needs approver facts")
        if not self.tenant:
            object.__setattr__(self, "tenant", self.caller.tenant if self.caller else "")
        if not self.tenant:
            raise ValueError("a principal needs a tenant")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CheckBody(_Body):
    tool: str = Field(min_length=1, max_length=200)
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=200)


class ToolBody(_Body):
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=200)


class DraftApproveBody(_Body):
    accept_findings: bool = False


class DraftRejectBody(_Body):
    reason: str = Field(min_length=1, max_length=2000)


class BulkApproveBody(_Body):
    action_ids: list[str] = Field(min_length=1, max_length=200)


class ExecutedBody(_Body):
    ok: bool
    detail: str = Field(default="", max_length=200)


IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class RateLimits:
    """Gateway rate limits. ``enabled=False`` turns them off (only for a proxy that limits in front, see
    docs/DEPLOYMENT.md). Defaults: 20 requests/s per token with bursts of 60; 2/s per address without a valid token,
    bursts of 10. ``trusted_proxies`` are networks whose ``X-Forwarded-For`` header is believed."""

    enabled: bool = True
    per_token: Rate = field(default_factory=lambda: Rate(per_second=20.0, burst=60))
    per_address: Rate = field(default_factory=lambda: Rate(per_second=2.0, burst=10))
    trusted_proxies: Sequence[IpNetwork] = field(
        default_factory=lambda: (ipaddress.ip_network("127.0.0.1/32"), ipaddress.ip_network("::1/128"))
    )
    max_keys: int = 10_000


def client_address(peer: str | None, forwarded_for: str | None, trusted: Sequence[IpNetwork]) -> str:
    """The address a request is limited by: the peer, unless the peer is a trusted proxy, in which case the last
    ``X-Forwarded-For`` hop that is not itself trusted (earlier hops can be forged by the client)."""

    def ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
        try:
            return ipaddress.ip_address(text.strip())
        except ValueError:
            return None

    def is_trusted(a: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        return any(a.version == n.version and a in n for n in trusted)

    p = ip(peer or "")
    if p is None:
        return peer or "unknown"
    if not is_trusted(p) or not forwarded_for:
        return str(p)
    for hop in reversed(forwarded_for.split(",")):
        a = ip(hop)
        if a is None:
            return str(p)  # a malformed hop: do not guess, limit the proxy's own address
        if not is_trusted(a):
            return str(a)
    return str(p)


def masked(address: str) -> str:
    """An address for the log, with the host part hidden (rule 10)."""
    try:
        a = ipaddress.ip_address(address)
    except ValueError:
        return "unknown"
    prefix = 24 if a.version == 4 else 48
    return str(ipaddress.ip_network(f"{a}/{prefix}", strict=False))


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _status(chk: Check) -> int:
    if chk.duplicate_of is not None:
        return 409
    return {Verdict.ALLOW: 200, Verdict.HOLD: 202}.get(chk.verdict, 403)


def _view(chk: Check, result: JsonValue = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "action_id": chk.action_id,
        "verdict": chk.verdict.value,
        "reason": chk.reason,
        "required_roles": sorted(chk.required_roles),
        "duplicate_of": chk.duplicate_of,
        "policy_version": chk.decision.policy_version,
        "fired": [r.text for r in chk.decision.fired],
    }
    if result is not None:
        out["result"] = result
    return out


def _deny(status: int, reason: str) -> JSONResponse:
    return JSONResponse({"verdict": "deny", "reason": reason}, status_code=status)


def create_app(  # noqa: PLR0915 - one closure per route keeps each route next to its auth check
    service: GuardService,
    tokens: Mapping[str, Principal],
    executors: Mapping[str, Executor] | None = None,
    drafts: DraftStore | None = None,
    limits: RateLimits | None = None,
) -> FastAPI:
    """Build the gateway. ``tokens`` maps bearer tokens to principals (kept only as SHA-256 digests). ``limits``
    defaults to ``RateLimits()``: rate limiting is on unless turned off explicitly."""
    table = {_digest(t): p for t, p in tokens.items()}
    run = dict(executors or {})
    lim = RateLimits() if limits is None else limits
    by_token = Limiter(lim.per_token, max_keys=lim.max_keys)
    by_address = Limiter(lim.per_address, max_keys=lim.max_keys)
    app = FastAPI(title="QEDRA Guard gateway", docs_url=None, redoc_url=None, openapi_url=None)

    def lookup(authorization: str | None) -> tuple[bytes, Principal] | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        d = _digest(authorization.removeprefix("Bearer ").strip())
        return next(((k, p) for k, p in table.items() if hmac.compare_digest(k, d)), None)

    @app.middleware("http")
    async def _rate_limit(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if not lim.enabled or request.url.path == "/v1/health":
            return await call_next(request)
        found = lookup(request.headers.get("authorization"))
        if found is not None:
            key, p = found
            out = by_token.take(key.hex())
            who = f"{p.role.value} token for tenant {p.tenant}"
        else:
            peer = request.client.host if request.client else None
            addr = client_address(peer, request.headers.get("x-forwarded-for"), lim.trusted_proxies)
            out = by_address.take(addr)
            who = f"requests without a valid token from {masked(addr)}"
        if out.allowed:
            return await call_next(request)
        if out.newly_limited:
            log.warning("rate limited: %s", who)
        r = _deny(429, "rate_limited")
        r.headers["Retry-After"] = str(max(1, math.ceil(out.retry_after)))
        return r

    @app.exception_handler(Exception)
    async def _fail_closed(_: Request, exc: Exception) -> JSONResponse:
        log.error("gateway error: %s", type(exc).__name__)
        return _deny(500, "gateway_error")

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException) -> JSONResponse:
        return _deny(exc.status_code, str(exc.detail))

    def principal(authorization: str | None, want: Role) -> Principal:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "missing bearer token")
        hit = lookup(authorization)
        if hit is None:
            raise HTTPException(401, "unknown token")
        found = hit[1]
        if found.role is not want:
            raise HTTPException(403, f"this endpoint needs an {want.value} token")
        return found

    def agent(authorization: str | None) -> Caller:
        c = principal(authorization, Role.AGENT).caller
        assert c is not None  # noqa: S101 - Principal guarantees it
        return c

    @app.get("/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/check")
    def check(body: CheckBody, authorization: str | None = Header(default=None)) -> JSONResponse:
        c = agent(authorization)
        chk = service.check(body.tool, body.arguments, c, idempotency_key=body.idempotency_key)
        return JSONResponse(_view(chk), status_code=_status(chk))

    @app.post("/v1/tools/{tool}")
    def call_tool(tool: str, body: ToolBody, authorization: str | None = Header(default=None)) -> JSONResponse:
        c = agent(authorization)
        if tool not in run:
            raise HTTPException(404, f"no executor registered for {tool}")
        chk = service.check(tool, body.arguments, c, idempotency_key=body.idempotency_key)
        if chk.verdict is not Verdict.ALLOW or chk.duplicate_of is not None:
            return JSONResponse(_view(chk), status_code=_status(chk))
        return JSONResponse(_view(chk, _execute(c, chk.action_id, tool, dict(body.arguments))))

    def _execute(c: Caller, action_id: str, tool: str, arguments: dict[str, Any]) -> JsonValue:
        try:
            out = run[tool](arguments)
        except Exception as e:
            service.record_execution(c.tenant, action_id, ok=False, detail=type(e).__name__)
            raise HTTPException(502, f"tool failed: {type(e).__name__}") from e
        service.record_execution(c.tenant, action_id, ok=True)
        return out

    @app.get("/v1/audit")
    def audit(
        after: int = 0, limit: int = 200, authorization: str | None = Header(default=None)
    ) -> list[dict[str, Any]]:
        p = principal(authorization, Role.APPROVER)
        return service.audit(p.tenant, after, limit)

    @app.get("/v1/audit/verify")
    def audit_verify(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        principal(authorization, Role.APPROVER)
        return service.verify_audit()

    @app.get("/v1/audit/export")
    def audit_export(fmt: str = Query("json", alias="format", pattern="^(json|csv)$"),
                     authorization: str | None = Header(default=None)) -> Response:  # fmt: skip
        p = principal(authorization, Role.APPROVER)
        media = "text/csv" if fmt == "csv" else "application/json"
        name = "qedra-audit-" + re.sub(r"[^A-Za-z0-9_.-]", "_", p.tenant) + f".{fmt}"
        return Response(service.export_audit(p.tenant, fmt), media_type=media,
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})  # fmt: skip

    @app.get("/v1/held")
    def held(authorization: str | None = Header(default=None)) -> list[dict[str, Any]]:
        p = principal(authorization, Role.APPROVER)
        return service.held(p.tenant)

    @app.post("/v1/held/approve-bulk")
    def approve_bulk(body: BulkApproveBody, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        """Each call approved and re-decided on its own, in submission order (spec 5.4)."""
        p = principal(authorization, Role.APPROVER)
        assert p.approver is not None  # noqa: S101 - Principal guarantees it
        return {"results": service.approve_bulk(p.tenant, body.action_ids, p.approver)}

    @app.post("/v1/held/{action_id}/approve")
    def approve(action_id: str, authorization: str | None = Header(default=None)) -> JSONResponse:
        p = principal(authorization, Role.APPROVER)
        assert p.approver is not None  # noqa: S101 - Principal guarantees it
        try:
            chk = service.approve(p.tenant, action_id, p.approver)
        except ApprovalRefusedError as e:
            raise HTTPException(409, f"approval refused: {e}") from e
        return JSONResponse(_view(chk), status_code=_status(chk))

    @app.post("/v1/held/{action_id}/reject")
    def reject(action_id: str, authorization: str | None = Header(default=None)) -> JSONResponse:
        p = principal(authorization, Role.APPROVER)
        assert p.approver is not None  # noqa: S101 - Principal guarantees it
        try:
            chk = service.reject(p.tenant, action_id, p.approver)
        except ApprovalRefusedError as e:
            raise HTTPException(409, f"rejection refused: {e}") from e
        return JSONResponse(_view(chk), status_code=403)

    @app.post("/v1/held/{action_id}/release")
    def release(action_id: str, authorization: str | None = Header(default=None)) -> JSONResponse:
        c = agent(authorization)
        try:
            tool, arguments = service.release(c.tenant, action_id, actor=c.agent_id)
        except ApprovalRefusedError as e:
            raise HTTPException(409, f"release refused: {e}") from e
        if tool not in run:
            service.record_execution(c.tenant, action_id, ok=False, detail="no executor")
            raise HTTPException(404, f"no executor registered for {tool}")
        result = _execute(c, action_id, tool, arguments)
        return JSONResponse({"action_id": action_id, "verdict": "allow", "result": result})

    @app.post("/v1/held/{action_id}/claim")
    def claim(action_id: str, authorization: str | None = Header(default=None)) -> JSONResponse:
        """Like release, but the caller executes the call itself (the MCP proxy forwards it upstream)."""
        c = agent(authorization)
        try:
            tool, arguments = service.release(c.tenant, action_id, actor=c.agent_id)
        except ApprovalRefusedError as e:
            raise HTTPException(409, f"claim refused: {e}") from e
        return JSONResponse({"action_id": action_id, "verdict": "allow", "tool": tool, "arguments": arguments})

    @app.post("/v1/actions/{action_id}/executed")
    def executed(action_id: str, body: ExecutedBody, authorization: str | None = Header(default=None)) -> JSONResponse:
        c = agent(authorization)
        service.record_execution(c.tenant, action_id, ok=body.ok, detail=body.detail)
        return JSONResponse({"recorded": True})

    # ---- policy drafts (M11): approver tokens whose user holds policy_editor; the store enforces the role --------

    def draft_store() -> DraftStore:
        if drafts is None:
            raise HTTPException(404, "policy drafts are not enabled on this gateway")
        return drafts

    def editor(authorization: str | None) -> UserFacts:
        p = principal(authorization, Role.APPROVER)
        assert p.approver is not None  # noqa: S101 - Principal guarantees it
        return p.approver

    def drafted(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except DraftRefusedError as e:
            raise HTTPException(409, f"draft refused: {e}") from e

    @app.get("/v1/drafts")
    def drafts_list(authorization: str | None = Header(default=None)) -> list[dict[str, Any]]:
        editor(authorization)
        return draft_store().all()

    @app.get("/v1/drafts/{draft_id}")
    def drafts_get(draft_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        editor(authorization)
        row: dict[str, Any] = drafted(lambda: draft_store().get(draft_id))
        row["report"] = json.loads(row["report"]) if row.get("report") else None
        row["notes"] = json.loads(row["notes"])
        return row

    @app.post("/v1/drafts/{draft_id}/approve")
    def drafts_approve(
        draft_id: str, body: DraftApproveBody, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        u = editor(authorization)
        drafted(lambda: draft_store().approve(draft_id, u, service.clock(), accept_findings=body.accept_findings))
        return {"draft_id": draft_id, "state": "approved"}

    @app.post("/v1/drafts/{draft_id}/reject")
    def drafts_reject(
        draft_id: str, body: DraftRejectBody, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        u = editor(authorization)
        drafted(lambda: draft_store().reject(draft_id, u, service.clock(), body.reason))
        return {"draft_id": draft_id, "state": "rejected"}

    @app.post("/v1/drafts/{draft_id}/activate")
    def drafts_activate(draft_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        u = editor(authorization)
        if "policy_editor" not in u.roles:
            raise HTTPException(403, "activating a policy draft needs the policy_editor role")
        cp = drafted(lambda: draft_store().activate(draft_id, service.clock()))
        return {"draft_id": draft_id, "state": "activated", "policy": cp.policy.name, "version": cp.version}

    return app
