"""QEDRA REST API (spec 9): Verify scans and policy analysis as queued jobs, plus fast PLX parse/type-check for
the dashboard's policy editor. Guard decisions, approvals and the audit log are served by the Guard gateway
(``qedra guard serve``), which stays LLM-free and separate from this analysis service.

Security: every route except /v1/health needs ``Authorization: Bearer <QEDRA_API_TOKEN>``. Scans read only
projects under the configured root (no uploads in v0.1); the code itself is compiled and run only in the sandbox.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from qedra import __version__
from qedra.api.jobs import JobQueue, QueueFullError, Runner
from qedra.core.metrics import Registry, instrument
from qedra.core.plx.binding_file import binding_from_dict
from qedra.core.plx.parser import PlxSyntaxError
from qedra.core.plx.types import PlxTypeError
from qedra.core.ratelimit import Rate, RateLimits, client_address, make_limiter, masked
from qedra.report import policy as pr
from qedra.report import verify as vr


class FixBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    explanation: str = ""
    edits: list[dict[str, str]]


class ScanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: str = Field(description="path relative to the API's project root")
    fixture: str | None = None
    test_paths: list[str] = []
    invariant_runs: int = Field(512, ge=1, le=100_000)
    halmos_timeout_s: float = Field(600.0, gt=0, le=7200)
    fix: FixBody | None = None


class PolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(max_length=200_000)
    file: str = "policy.plx"
    tools: Any = None
    overlay: Any = None
    binding: dict[str, Any] | None = None
    facts: dict[str, Any] | None = None
    bound: int = Field(8, ge=1, le=16)


def _policy(body: PolicyBody) -> Any:
    return pr.checked_policy(body.source, tools=body.tools, overlay=body.overlay,
                             binding=binding_from_dict(body.binding) if body.binding else None)  # fmt: skip


def scan_runner(root: Path) -> Runner:
    def run(params: dict[str, Any]) -> dict[str, Any]:
        from qedra.adapters.evm_code.fix import Edit  # noqa: PLC0415 - heavy imports only in the worker
        from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE  # noqa: PLC0415
        from qedra.adapters.evm_code.project import DEFAULT_SOLC, SuppliedFix, scan_project  # noqa: PLC0415
        from qedra.adapters.evm_code.scan import ScanConfig  # noqa: PLC0415

        b = ScanBody.model_validate(params)
        cfg = ScanConfig(solc=DEFAULT_SOLC, image=ANALYSER_IMAGE, invariant_runs=b.invariant_runs,
                         halmos_timeout_s=b.halmos_timeout_s)  # fmt: skip
        fix = SuppliedFix(b.fix.explanation, [Edit.model_validate(e) for e in b.fix.edits]) if b.fix else None
        reports = scan_project(resolve_project(root, b.project), cfg, fixture=b.fixture,
                               paths=tuple(b.test_paths), fix=fix)  # fmt: skip
        return {"reports": [r.model_dump(mode="json", by_alias=True) for r in reports]}

    return run


def policy_runner(params: dict[str, Any]) -> dict[str, Any]:
    b = PolicyBody.model_validate(params)
    facts = pr.FactsFile.model_validate(b.facts or {}).facts()
    rep = pr.analyse(_policy(b), b.file, facts, n_max=b.bound)
    return {"report": rep.model_dump(mode="json", by_alias=True)}


def default_runners(root: Path) -> dict[str, Runner]:
    return {"scan": scan_runner(root), "policy_analysis": policy_runner}


def resolve_project(root: Path, rel: str) -> Path:
    """A project directory strictly inside ``root`` (no absolute paths, no ``..``, no symlink escapes)."""
    if Path(rel).is_absolute():
        raise ValueError("project must be relative to the API root")
    p = (root / rel).resolve()
    if not p.is_relative_to(root.resolve()) or not p.is_dir():
        raise ValueError("project is not a directory inside the API root")
    return p


log = logging.getLogger("qedra.api")


@dataclass(frozen=True)
class ApiLimits:
    """REST API limits (M13, SECURITY_REVIEW #26). ``requests``: every request, per token or, without a valid
    token, per client address. ``submissions``: new scan and policy-analysis jobs, which are expensive. A job is
    also refused while ``max_pending`` jobs are queued or running."""

    requests: RateLimits = field(
        default_factory=lambda: RateLimits(
            per_token=Rate(per_second=10.0, burst=30), per_address=Rate(per_second=2.0, burst=10)
        )
    )
    submissions: Rate = field(default_factory=lambda: Rate(per_second=0.2, burst=10))
    max_pending: int = 20


def create_app(  # noqa: PLR0915 - one closure per route, next to its auth dependency
    engine: Engine, token: str, root: Path, *, cors_origins: tuple[str, ...] = (),
               runners: dict[str, Runner] | None = None, workers: int = 1,
               limits: ApiLimits | None = None, external_worker: bool = False) -> FastAPI:  # fmt: skip
    """The REST API. With ``external_worker`` it only records jobs; ``qedra api worker`` processes run them (and
    only they need the Docker socket)."""
    if len(token) < 16:
        raise ValueError("QEDRA_API_TOKEN must be at least 16 characters")
    digest = hashlib.sha256(token.encode()).hexdigest()
    lim = limits or ApiLimits()
    queue = JobQueue(engine, runners or default_runners(root), workers,
                     max_pending=lim.max_pending if lim.requests.enabled else None,
                     inline=not external_worker)  # fmt: skip
    by_token = make_limiter(lim.requests.per_token, lim.requests, "api:token")
    by_address = make_limiter(lim.requests.per_address, lim.requests, "api:address")
    jobs_limit = make_limiter(lim.submissions, lim.requests, "api:jobs")
    app = FastAPI(title="QEDRA API", version=__version__, docs_url=None, redoc_url=None)
    app.state.queue = queue
    reg = Registry("qedra_api")
    submitted = reg.counter("jobs_submitted_total", "Jobs accepted, by kind", ("kind",))
    reg.gauge("jobs_pending", "Jobs queued or running", queue.pending)
    if cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(cors_origins), allow_methods=["GET", "POST"],
                           allow_headers=["Authorization", "Content-Type"])  # fmt: skip

    def valid(authorization: str | None) -> bool:
        if not authorization or not authorization.startswith("Bearer "):
            return False
        got = hashlib.sha256(authorization.removeprefix("Bearer ").strip().encode()).hexdigest()
        return hmac.compare_digest(got, digest)

    def too_many(retry_after: float, detail: str = "rate_limited") -> JSONResponse:
        r = JSONResponse({"detail": detail}, status_code=429)
        r.headers["Retry-After"] = str(max(1, math.ceil(retry_after)))
        return r

    @app.middleware("http")
    async def _rate_limit(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if not lim.requests.enabled or request.url.path == "/v1/health":
            return await call_next(request)
        if valid(request.headers.get("authorization")):
            out, who = by_token.take("token"), "the API token"
            if out.allowed and request.method == "POST" and request.url.path in {"/v1/scans", "/v1/policy/analyses"}:
                out, who = jobs_limit.take("token"), "job submissions"
        else:
            peer = request.client.host if request.client else None
            addr = client_address(peer, request.headers.get("x-forwarded-for"), lim.requests.trusted_proxies)
            out, who = by_address.take(addr), f"requests without a valid token from {masked(addr)}"
        if out.allowed:
            return await call_next(request)
        if out.newly_limited:
            log.warning("rate limited: %s", who)
        return too_many(out.retry_after)

    def submit(kind: str, params: dict[str, Any]) -> dict[str, str]:
        try:
            out = {"job": queue.submit(kind, params)}
        except QueueFullError as e:
            raise HTTPException(429, f"queue_full: {e}", headers={"Retry-After": "60"}) from e
        submitted.inc(kind=kind)
        return out

    def auth(authorization: str | None = Header(default=None)) -> None:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "missing bearer token")
        got = hashlib.sha256(authorization.removeprefix("Bearer ").strip().encode()).hexdigest()
        if not hmac.compare_digest(got, digest):
            raise HTTPException(401, "unknown token")

    @app.get("/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.post("/v1/scans", status_code=202, dependencies=[Depends(auth)])
    def submit_scan(body: ScanBody) -> dict[str, str]:
        try:
            resolve_project(root, body.project)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return submit("scan", body.model_dump(mode="json"))

    @app.post("/v1/policy/analyses", status_code=202, dependencies=[Depends(auth)])
    def submit_policy(body: PolicyBody) -> dict[str, str]:
        return submit("policy_analysis", body.model_dump(mode="json"))

    @app.post("/v1/policy/parse", dependencies=[Depends(auth)])
    def parse(body: PolicyBody) -> dict[str, Any]:
        """Parse and type-check only (fast, for live editor feedback). Analysis results come from a job."""
        try:
            cp = _policy(body)
        except PlxSyntaxError as e:
            return {"ok": False, "errors": [{"line": e.line, "column": e.column, "message": e.message}]}
        except PlxTypeError as e:
            return {"ok": False, "errors": [{"line": s.line, "column": s.column, "message": m} for s, m in e.problems]}
        except (pr.BindingNotFoundError, ValueError) as e:
            return {"ok": False, "errors": [{"line": 1, "column": 1, "message": str(e)}]}
        return {"ok": True, "errors": [], "policy": cp.policy.name, "rules": len(cp.policy.rules),
                "goals": len(cp.policy.goals)}  # fmt: skip

    @app.get("/v1/jobs", dependencies=[Depends(auth)])
    def list_jobs(kind: str | None = None) -> list[dict[str, Any]]:
        return queue.list(kind)

    def job(jid: str) -> dict[str, Any]:
        j = queue.get(jid)
        if j is None:
            raise HTTPException(404, "no such job")
        return j

    @app.get("/v1/jobs/{jid}", dependencies=[Depends(auth)])
    def get_job(jid: str) -> dict[str, Any]:
        return job(jid)

    @app.get("/v1/jobs/{jid}/report", dependencies=[Depends(auth)], response_model=None)
    def report(  # noqa: PLR0911 - one return per format
        jid: str, format: Literal["json", "md", "html", "sarif"] = "json",
               index: int = 0) -> JSONResponse | PlainTextResponse | HTMLResponse:  # fmt: skip
        j = job(jid)
        if j["status"] != "done":
            raise HTTPException(409, f"job is {j['status']}")
        if j["kind"] == "scan":
            reps = j["result"]["reports"]
            if not 0 <= index < len(reps):
                raise HTTPException(404, "no such report")
            r = vr.VerifyReport.model_validate(reps[index])
            if format == "md":
                return PlainTextResponse(vr.to_markdown(r), media_type="text/markdown")
            if format == "html":
                return HTMLResponse(vr.to_html(r))
            if format == "sarif":
                return JSONResponse(vr.to_sarif(r))
            return JSONResponse(reps[index])
        p = pr.PolicyReport.model_validate(j["result"]["report"])
        if format == "md":
            return PlainTextResponse(pr.to_markdown(p), media_type="text/markdown")
        if format == "sarif":
            return JSONResponse(pr.sarif([(p, p.file)]))
        if format == "html":
            raise HTTPException(400, "policy reports are available as json, md or sarif")
        return JSONResponse(j["result"]["report"])

    @app.get("/v1/jobs/{jid}/poc", dependencies=[Depends(auth)])
    def poc(jid: str, index: int = 0) -> PlainTextResponse:
        j = job(jid)
        if j["status"] != "done" or j["kind"] != "scan":
            raise HTTPException(409, "no finished scan")
        src = j["result"]["reports"][index].get("poc_source")
        if not src:
            raise HTTPException(404, "this scan reproduced no finding")
        return PlainTextResponse(src, media_type="text/plain",
                                 headers={"Content-Disposition": 'attachment; filename="QedraPoc.t.sol"'})  # fmt: skip

    instrument(app, reg)  # last, so its timing wraps the rate limit too
    return app
