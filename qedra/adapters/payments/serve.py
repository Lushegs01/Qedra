"""``qedra guard serve``: build a running gateway from one JSON config file.

Config (paths relative to the config file)::

    {
      "database": "sqlite:///guard.db",            // default: in-memory
      "tools": "tools.json",                       // MCP tools/list result or OpenAPI 3 document
      "overlay": "overlay.json",                   // money, PII and idempotency facts the schema cannot state
      "policies": ["payouts.plx"],
      "beneficiaries": [{"id": "0123456789", "age_hours": 720, "verification_tier": 2, "country": "NG"}],
      "rate_limit": {"per_token": {"per_second": 20, "burst": 60},   // the defaults; see RateLimitConf
                     "per_address": {"per_second": 2, "burst": 10},
                     "trusted_proxies": ["127.0.0.1/32", "::1/128"],
                     "shared": false},                // true: buckets in the database, shared by all gateways
      "principals": [
        {"token_env": "QEDRA_AGENT_TOKEN", "role": "agent", "tenant": "demo", "agent_id": "payout-agent",
         "user": {"id": "u-ops", "roles": ["ops"], "role": "ops"}},
        {"token_env": "QEDRA_LEAD_TOKEN", "role": "approver", "tenant": "demo",
         "approver": {"id": "u-lead", "roles": ["finance_lead"]}}
      ]
    }

Tokens are never in the file: each principal names the environment variable that holds its token (rule 10). A
missing variable, an unknown tool in a policy, or a policy that fails to type-check stops the server from starting.
"""

from __future__ import annotations

import ipaddress
import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, field_validator

from qedra.adapters.payments.gateway import Executor, Principal, Role, create_app
from qedra.adapters.payments.guard import Caller, GuardService, static_context
from qedra.adapters.payments.schema_import import import_mcp_tools, import_openapi, parse_overlay
from qedra.core.drafting.store import DraftStore
from qedra.core.models.context import BeneficiaryRecord, UserFacts
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.ratelimit import Rate, RateLimits
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import Store, make_engine


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserConf(_Strict):
    id: str
    roles: list[str] = []
    role: str | None = None


class PrincipalConf(_Strict):
    token_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")
    role: Role
    tenant: str
    agent_id: str | None = None
    user: UserConf | None = None
    approver: UserConf | None = None


class BeneficiaryConf(_Strict):
    id: str
    age_hours: int = Field(ge=0)
    verification_tier: int = Field(ge=0, default=0)
    country: str = Field(pattern=r"^[A-Z]{2}$")


class RetentionConf(_Strict):
    """M13 retention. Unset fields keep the defaults: actions at the spec floor (longest window + 24h), the
    audit log forever. Audit entries are pruned only after being exported to ``audit_export_dir``."""

    actions_days: int | None = Field(default=None, ge=1)
    audit_days: int | None = Field(default=None, ge=1)
    audit_export_dir: str | None = None


class RateConf(_Strict):
    per_second: float = Field(gt=0, le=100_000)
    burst: int = Field(ge=1, le=1_000_000)

    def rate(self) -> Rate:
        return Rate(per_second=self.per_second, burst=self.burst)


class RateLimitConf(_Strict):
    """M13 gateway rate limits (docs/SECURITY_REVIEW.md #26). On by default. ``per_address`` applies to requests
    without a valid token. ``trusted_proxies`` lists the networks whose ``X-Forwarded-For`` header is believed: the
    TLS proxy in front of the gateway, and nothing a client can reach directly. ``shared``: keep the buckets in the
    Guard database, so every gateway process using it draws from the same ones (needed behind a load balancer)."""

    enabled: bool = True
    shared: bool = False
    per_token: RateConf = RateConf(per_second=20, burst=60)
    per_address: RateConf = RateConf(per_second=2, burst=10)
    trusted_proxies: list[str] = ["127.0.0.1/32", "::1/128"]

    @field_validator("trusted_proxies")
    @classmethod
    def _networks(cls, v: list[str]) -> list[str]:
        for n in v:
            ipaddress.ip_network(n, strict=True)  # a typo must stop the server, not trust the wrong network
        return v

    def limits(self, database: str | None = None) -> RateLimits:
        return RateLimits(
            enabled=self.enabled,
            shared_url=database if self.shared else None,
            per_token=self.per_token.rate(),
            per_address=self.per_address.rate(),
            trusted_proxies=tuple(ipaddress.ip_network(n) for n in self.trusted_proxies),
        )


class GuardConfig(_Strict):
    database: str = "sqlite:///:memory:"
    retention: RetentionConf = RetentionConf()
    rate_limit: RateLimitConf = RateLimitConf()
    tools: str
    overlay: str | None = None
    policies: list[str] = Field(min_length=1)
    beneficiaries: list[BeneficiaryConf] = []
    principals: list[PrincipalConf] = Field(min_length=1)


class ConfigError(ValueError):
    pass


def _user(u: UserConf) -> UserFacts:
    return UserFacts(id=u.id, roles=frozenset(u.roles), role=u.role)


def build(
    config_path: Path, env: Mapping[str, str] | None = None, executors: Mapping[str, Executor] | None = None
) -> tuple[FastAPI, GuardService]:
    env = os.environ if env is None else env
    base = config_path.parent
    cfg = GuardConfig.model_validate_json(config_path.read_text())
    tools_doc = json.loads((base / cfg.tools).read_text())
    overlay_doc = json.loads((base / cfg.overlay).read_text()) if cfg.overlay else None
    overlay = parse_overlay(overlay_doc) if overlay_doc else None
    reports = import_openapi(tools_doc, overlay) if "openapi" in tools_doc else import_mcp_tools(tools_doc, overlay)
    bindings = {r.tool: r.binding for r in reports}
    now = datetime.now(UTC)
    engine = GuardEngine(Store(make_engine(cfg.database)))
    for rel in cfg.policies:
        policy = parse_one((base / rel).read_text())
        if policy.target_kind is not TargetKind.TOOL or policy.target not in bindings:
            raise ConfigError(f"{rel}: policy targets {policy.target!r}, which is not an imported tool")
        engine.activate(check(policy, bindings[policy.target]), now)
    drafts = DraftStore(engine, tools=tools_doc, overlay=overlay_doc)
    drafts.reactivate(now)  # approved, activated drafts (M11) apply on top of the configured policy files
    bens = {
        b.id: BeneficiaryRecord(
            id=b.id,
            first_seen=now - timedelta(hours=b.age_hours),
            verification_tier=b.verification_tier,
            country=b.country,
        )
        for b in cfg.beneficiaries
    }
    idem = {r.tool: r.idempotency_field for r in reports if r.idempotency_field}
    service = GuardService(engine, static_context(bens), idempotency_fields=idem)
    tokens: dict[str, Principal] = {}
    for p in cfg.principals:
        token = env.get(p.token_env)
        if not token:
            raise ConfigError(f"environment variable {p.token_env} is not set")
        if p.role is Role.AGENT:
            if p.agent_id is None:
                raise ConfigError("an agent principal needs agent_id")
            caller = Caller(p.tenant, p.agent_id, _user(p.user) if p.user else None)
            tokens[token] = Principal(Role.AGENT, caller=caller)
        else:
            if p.approver is None:
                raise ConfigError("an approver principal needs approver")
            tokens[token] = Principal(Role.APPROVER, approver=_user(p.approver), tenant=p.tenant)
    return create_app(service, tokens, executors, drafts, cfg.rate_limit.limits(cfg.database)), service


def describe(service: GuardService) -> dict[str, Any]:
    """What is active, for the startup log (no tokens, no personal data)."""
    return {
        f"{cp.binding.target_kind.value}:{cp.binding.target}": {"policy": cp.policy.name, "version": cp.version}
        for cp in service.engine.active_policies()
    }


def _days(d: int | None) -> timedelta | None:
    return None if d is None else timedelta(days=d)


def retention_settings(config_path: Path) -> tuple[timedelta | None, timedelta | None, Path | None]:
    """(actions period, audit period, export directory) from a Guard config; the directory is relative to it."""
    r = GuardConfig.model_validate_json(config_path.read_text()).retention
    out = None if r.audit_export_dir is None else (config_path.parent / r.audit_export_dir).resolve()
    if r.audit_days is not None and out is None:
        raise ConfigError("retention.audit_days needs retention.audit_export_dir: entries are exported first")
    return _days(r.actions_days), _days(r.audit_days), out
