"""QEDRA command-line interface. Commands are added milestone by milestone; none is stubbed with fake output."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from qedra import __version__
from qedra.adapters.payments.mock_bank import MockBank
from qedra.adapters.payments.mock_bank_http import create_bank_app
from qedra.adapters.payments.serve import build, describe
from qedra.core.models.money import Money
from qedra.serving import Listen, problem, uvicorn_kwargs

app = typer.Typer(no_args_is_help=True, add_completion=False)
guard = typer.Typer(no_args_is_help=True, help="Guard: pre-execution firewall for agents that move money.")
mockbank = typer.Typer(no_args_is_help=True, help="The mock bank used by tests and demos (no real money).")
policy = typer.Typer(no_args_is_help=True, help="Static analysis of PLX policies (Z3): consistency, loopholes.")
app.add_typer(guard, name="guard")
app.add_typer(mockbank, name="mock-bank")
api = typer.Typer(no_args_is_help=True, help="REST API: Verify scans and policy analysis as queued jobs.")
app.add_typer(policy, name="policy")
audit_app = typer.Typer(no_args_is_help=True, help="Guard's audit log: export (CSV/JSON) and offline verification.")
app.add_typer(audit_app, name="audit")
sarif_app = typer.Typer(no_args_is_help=True, help="Turn SARIF from scan/policy check into CI annotations.")
app.add_typer(api, name="api")
app.add_typer(sarif_app, name="sarif")


def _db_url(database: str) -> str:
    """A SQLAlchemy URL as given, or a plain path turned into a SQLite URL."""
    return database if "://" in database else f"sqlite:///{Path(database).resolve()}"


@app.callback()
def main() -> None:
    """QEDRA: can this action move money in a way it never should?"""


@app.command()
def version() -> None:
    """Print the QEDRA version."""
    typer.echo(__version__)


TlsCert = Annotated[
    Path | None, typer.Option(exists=True, dir_okay=False, help="Serve HTTPS with this certificate (PEM chain)")
]
TlsKey = Annotated[Path | None, typer.Option(exists=True, dir_okay=False, help="Private key for --tls-cert (PEM)")]
BehindProxy = Annotated[
    bool,
    typer.Option(help="Plaintext on a non-local address is allowed only behind a TLS-terminating proxy; say so"),
]


def _listen_or_exit(listen: Listen, name: str) -> Listen:
    if (why := problem(listen)) is not None:
        typer.echo(f"qedra {name}: {why}", err=True)
        raise typer.Exit(2)
    return listen


@guard.command("serve")
def guard_serve(
    *,
    config: Annotated[Path, typer.Option("--config", "-c", exists=True, dir_okay=False, help="Guard config (JSON)")],
    host: Annotated[str, typer.Option(help="Address to bind (non-local needs TLS, see --tls-cert)")] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8787,
    tls_cert: TlsCert = None,
    tls_key: TlsKey = None,
    behind_tls_proxy: BehindProxy = False,
) -> None:
    """Run the Guard HTTP gateway (decisions for the MCP proxy, the SDKs and REST tool calls)."""
    listen = _listen_or_exit(Listen(host, port, tls_cert, tls_key, behind_tls_proxy), "guard")
    api, service = build(config)
    typer.echo(f"qedra guard: policies {json.dumps(describe(service))}", err=True)
    uvicorn.run(api, **uvicorn_kwargs(listen))


@guard.command("retain")
def guard_retain(
    *,
    config: Annotated[Path, typer.Option("--config", "-c", exists=True, dir_okay=False, help="Guard config (JSON)")],
) -> None:
    """Apply the config's retention settings once (run it from cron). Audit entries are exported, read back and
    verified before any is deleted; actions are never kept for less than the longest window + 24h."""
    from datetime import UTC, datetime  # noqa: PLC0415

    from qedra.adapters.payments.serve import retention_settings  # noqa: PLC0415
    from qedra.core.runtime.retention import RetentionError, apply  # noqa: PLC0415

    actions_keep, audit_keep, export_dir = retention_settings(config)
    _api, service = build(config)
    try:
        r = apply(service.engine, datetime.now(UTC), actions_keep=actions_keep, audit_keep=audit_keep,
                  export_dir=export_dir)  # fmt: skip
    except RetentionError as e:
        typer.echo(f"qedra guard retain: refused: {e}", err=True)
        raise typer.Exit(2) from e
    out = {
        "actions_removed": r.actions_removed,
        "action_retention_hours": r.action_retention.total_seconds() / 3600,
        "raised_to_floor": r.raised_to_floor,
        "audit_removed": r.audit_removed,
        "export_file": None if r.export_file is None else str(r.export_file),
        "export_sha256": r.export_sha256,
    }
    typer.echo(json.dumps(out, indent=1))


@audit_app.command("export")
def audit_export(
    *,
    database: Annotated[str, typer.Option(help="Guard database URL or SQLite file path")],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False, help="File to write")],
    fmt: Annotated[str, typer.Option("--format", help="json or csv")] = "json",
    tenant: Annotated[str | None, typer.Option(help="Only this tenant's (and tenant-wide) entries")] = None,
) -> None:
    """Export the audit log with every hashed field, so it can be verified without QEDRA's database."""
    from qedra.core.runtime.audit_export import export_chain, export_tenant  # noqa: PLC0415
    from qedra.core.runtime.store import Store, make_engine  # noqa: PLC0415

    if fmt not in {"json", "csv"}:
        raise typer.BadParameter("--format must be json or csv")
    store = Store(make_engine(_db_url(database)))
    exp = export_chain(store) if tenant is None else export_tenant(store, tenant)
    out.write_text(exp.to_csv() if fmt == "csv" else exp.to_json(), encoding="utf-8")
    typer.echo(json.dumps({"file": str(out), "scope": exp.scope, "entries": len(exp.entries), "head": exp.head}))


@audit_app.command("verify-export")
def audit_verify_export(
    file: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    *,
    expected_head: Annotated[str | None, typer.Option(help="Head hash the export must end at")] = None,
    start_seq: Annotated[int | None, typer.Option(help="CSV only: sequence number before the first row")] = None,
    start_hash: Annotated[str | None, typer.Option(help="CSV only: hash before the first row")] = None,
) -> None:
    """Recompute every hash (and, for a whole-chain export, every link). Exit 0 if it verifies, 1 if not."""
    from qedra.core.runtime.audit_export import ExportFormatError, load, verify  # noqa: PLC0415

    try:
        exp = load(file.read_text(encoding="utf-8"), csv_start_seq=start_seq, csv_start_hash=start_hash)
    except ExportFormatError as e:
        typer.echo(f"not a verifiable export: {e}", err=True)
        raise typer.Exit(2) from e
    problems = verify(exp, expected_head=expected_head)
    links = "checked" if exp.scope == "chain" else "not checkable (tenant-scoped export)"
    typer.echo(json.dumps({"ok": not problems, "scope": exp.scope, "entries": len(exp.entries), "head": exp.head,
                           "links": links, "problems": [{"seq": p.seq, "problem": p.problem} for p in problems]},
                          indent=1))  # fmt: skip
    raise typer.Exit(1 if problems else 0)


@audit_app.command("anchor")
def audit_anchor(
    *,
    database: Annotated[
        str, typer.Option(envvar="QEDRA_GUARD_DATABASE", help="Guard database URL or SQLite file path")
    ],
    file: Annotated[Path, typer.Option(dir_okay=False, help="Anchor file (JSON Lines) outside the database's reach")],
) -> None:
    """Append the audit log's current head to the anchor file (run on a schedule; see docs/DEPLOYMENT.md)."""
    from datetime import UTC, datetime  # noqa: PLC0415

    from qedra.core.runtime.anchor import AnchorFileError, record_anchor  # noqa: PLC0415
    from qedra.core.runtime.store import Store, make_engine  # noqa: PLC0415

    try:
        a, written = record_anchor(Store(make_engine(_db_url(database))), file, datetime.now(UTC))
    except AnchorFileError as e:
        typer.echo(f"qedra audit: anchor file does not check out, not extending it: {e}", err=True)
        raise typer.Exit(1) from e
    typer.echo(json.dumps({"file": str(file), "seq": a.seq, "head": a.hash, "at": a.at, "written": written}))


@audit_app.command("check-anchors")
def audit_check_anchors(
    *,
    database: Annotated[
        str, typer.Option(envvar="QEDRA_GUARD_DATABASE", help="Guard database URL or SQLite file path")
    ],
    file: Annotated[Path, typer.Option(exists=True, dir_okay=False, help="Anchor file written by `audit anchor`")],
) -> None:
    """Check that the database still holds every anchored entry unchanged. Exit 0 if so, 1 if not."""
    from qedra.core.runtime.anchor import AnchorFileError, check_anchors  # noqa: PLC0415
    from qedra.core.runtime.store import Store, make_engine  # noqa: PLC0415

    store = Store(make_engine(_db_url(database)))
    try:
        res = check_anchors(store, file)
    except AnchorFileError as e:
        typer.echo(json.dumps({"ok": False, "problems": [{"seq": None, "problem": f"anchor file: {e}"}]}, indent=1))
        raise typer.Exit(1) from e
    chain = store.verify_audit()
    problems = [*res.problems, *chain]
    typer.echo(json.dumps({"ok": not problems, "anchors": res.anchors, "checked": res.checked, "pruned": res.pruned,
                           "problems": [{"seq": p.seq, "problem": p.problem} for p in problems]},
                          indent=1))  # fmt: skip
    raise typer.Exit(1 if problems else 0)


@api.command("serve")
def api_serve(
    *,
    root: Annotated[Path, typer.Option(exists=True, file_okay=False, help="Projects the API may scan live here")],
    database: Annotated[
        str, typer.Option(envvar="QEDRA_API_DATABASE", help="Job store: SQLAlchemy URL or SQLite file path")
    ] = "qedra-api.db",
    host: Annotated[str, typer.Option(help="Address to bind (non-local needs TLS, see --tls-cert)")] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8790,
    workers: Annotated[int, typer.Option(help="Concurrent jobs (each scan runs sandboxed containers)")] = 1,
    tls_cert: TlsCert = None,
    tls_key: TlsKey = None,
    behind_tls_proxy: BehindProxy = False,
    trusted_proxy: Annotated[
        list[str] | None,
        typer.Option(help="Network whose X-Forwarded-For is believed for rate limiting (repeatable; default loopback)"),
    ] = None,
    no_rate_limit: Annotated[
        bool, typer.Option(help="Turn rate limiting off (only when a proxy in front limits; see DEPLOYMENT.md)")
    ] = False,
    shared_rate_limit: Annotated[
        bool, typer.Option(help="Keep rate-limit buckets in --database, shared by every API process using it")
    ] = False,
    external_worker: Annotated[
        bool, typer.Option(help="Only record jobs; `qedra api worker` processes on the same --database run them")
    ] = False,
) -> None:
    """Run the REST API. Needs QEDRA_API_TOKEN (>= 16 characters) in the environment."""
    import ipaddress  # noqa: PLC0415
    import os  # noqa: PLC0415
    from dataclasses import replace  # noqa: PLC0415

    from qedra.api.app import ApiLimits, create_app  # noqa: PLC0415
    from qedra.core.runtime.store import make_engine  # noqa: PLC0415

    listen = _listen_or_exit(Listen(host, port, tls_cert, tls_key, behind_tls_proxy), "api")
    token = os.environ.get("QEDRA_API_TOKEN", "")
    if not token:
        typer.echo("qedra api: set QEDRA_API_TOKEN", err=True)
        raise typer.Exit(2)
    limits = ApiLimits()
    try:
        nets = tuple(ipaddress.ip_network(n, strict=True) for n in trusted_proxy or ())
    except ValueError as e:
        typer.echo(f"qedra api: bad --trusted-proxy: {e}", err=True)
        raise typer.Exit(2) from e
    req = limits.requests
    if nets:
        req = replace(req, trusted_proxies=(*req.trusted_proxies, *nets))
    shared = _db_url(database) if shared_rate_limit else None
    limits = replace(limits, requests=replace(req, enabled=not no_rate_limit, shared_url=shared))
    app = create_app(make_engine(_db_url(database)), token, root, workers=workers, limits=limits,
                     external_worker=external_worker)  # fmt: skip
    uvicorn.run(app, **uvicorn_kwargs(listen))


@api.command("worker")
def api_worker(
    *,
    root: Annotated[Path, typer.Option(exists=True, file_okay=False, help="Projects live here (as for serve)")],
    database: Annotated[
        str, typer.Option(envvar="QEDRA_API_DATABASE", help="The API's job store: SQLAlchemy URL or SQLite file path")
    ] = "qedra-api.db",
    workers: Annotated[int, typer.Option(min=1, help="Jobs run at once (each scan runs sandboxed containers)")] = 1,
    stale_after_minutes: Annotated[
        int, typer.Option(min=2, help="A running job with no heartbeat this long is failed (its worker stopped)")
    ] = 10,
) -> None:
    """Run queued API jobs (scans, policy analyses) for a `qedra api serve --external-worker`. Several may run."""
    from datetime import timedelta  # noqa: PLC0415

    from qedra.api.app import default_runners  # noqa: PLC0415
    from qedra.api.jobs import Worker  # noqa: PLC0415
    from qedra.core.runtime.store import make_engine  # noqa: PLC0415

    w = Worker(make_engine(_db_url(database)), default_runners(root),
               stale_after=timedelta(minutes=stale_after_minutes))  # fmt: skip
    typer.echo(f"qedra api worker: running up to {workers} job(s) at once", err=True)
    try:
        w.run(threads=workers)
    except KeyboardInterrupt:
        w.stop()


@mockbank.command("serve")
def mock_bank_serve(
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8788,
    balance: Annotated[list[str] | None, typer.Option(help="CODE=major units of funding, repeatable")] = None,
    beneficiary: Annotated[list[str] | None, typer.Option(help="account_number=name, repeatable")] = None,
) -> None:
    """Run the mock bank over HTTP (localhost only; for demos)."""
    pairs = [b.split("=", 1) for b in (balance or ["NGN=100000000"])]
    bank = MockBank(balances={c: Money.of(v, c) for c, v in pairs})
    for b in beneficiary or []:
        acct, name = b.split("=", 1)
        bank.register_beneficiary(acct, "000", name)
    uvicorn.run(create_bank_app(bank), host=host, port=port, log_level="warning")


# ---- Verify ------------------------------------------------------------------------------------------------------


@app.command()
def scan(  # noqa: PLR0917 - one option per scan setting
    path: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="Foundry project")],
    fixture: Annotated[str | None, typer.Option(help="Test contract whose setUp() deploys the system")] = None,
    test_path: Annotated[list[str] | None, typer.Option(help="Only compile these files (and imports)")] = None,
    out: Annotated[Path, typer.Option(help="Report directory")] = Path("qedra-report"),
    invariant_runs: Annotated[int, typer.Option(help="Fuzzer runs per property")] = 512,
    halmos_timeout: Annotated[float, typer.Option(help="Seconds per symbolic check")] = 600.0,
    solc: Annotated[str | None, typer.Option(help="solc path inside the analyser image")] = None,
    fix: Annotated[
        Path | None, typer.Option(exists=True, help="A fix to re-check (fix.json: explanation, edits)")
    ] = None,
    fail_on_violated: Annotated[bool, typer.Option(help="Exit 1 when any property is VIOLATED")] = True,
) -> None:
    """Scan a Foundry project with the property templates (no LLM). Writes JSON, Markdown, HTML and SARIF."""
    from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE  # noqa: PLC0415 - keep `qedra --help` fast
    from qedra.adapters.evm_code.project import DEFAULT_SOLC, SuppliedFix, scan_project  # noqa: PLC0415
    from qedra.adapters.evm_code.scan import ScanConfig  # noqa: PLC0415
    from qedra.report import verify as vr  # noqa: PLC0415

    cfg = ScanConfig(solc=solc or DEFAULT_SOLC, image=ANALYSER_IMAGE, invariant_runs=invariant_runs,
                     halmos_timeout_s=halmos_timeout)  # fmt: skip
    reports = scan_project(path, cfg, fixture=fixture, paths=tuple(test_path or ()),
                           fix=SuppliedFix.load(fix) if fix else None,
                           progress=lambda m: typer.echo(f"qedra: {m}", err=True))  # fmt: skip
    out.mkdir(parents=True, exist_ok=True)
    root = Path.cwd()
    prefix = _rel(path, root)
    runs = []
    for r in reports:
        stem = out / r.fixture
        stem.with_suffix(".json").write_text(r.to_json())
        stem.with_suffix(".md").write_text(vr.to_markdown(r))
        stem.with_suffix(".html").write_text(vr.to_html(r))
        if r.poc_source:
            (out / f"{r.fixture}.QedraPoc.t.sol").write_text(r.poc_source)
        runs.append(vr.to_sarif(r, uri_prefix=prefix)["runs"][0])
        typer.echo(vr.to_markdown(r))
    from qedra.report.annotate import merge  # noqa: PLC0415

    doc = merge([{"runs": [r]} for r in runs])
    (out / "qedra.sarif").write_text(json.dumps(doc, indent=2))
    if fail_on_violated and any(p.outcome == "VIOLATED" for r in reports for p in r.properties):
        raise typer.Exit(1)


def _rel(path: Path, root: Path) -> str:
    try:
        rel = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return ""
    return "" if rel == "." else rel + "/"


@app.command()
def prove(
    path: Annotated[Path, typer.Argument(exists=True, file_okay=False)],
    property_: Annotated[str, typer.Option("--property", help="The property, in English")],
) -> None:
    """Prove a property written in English (needs the LLM stage; not available in v0.1)."""
    typer.echo(
        "qedra prove: not available in this build. Turning an English property into a checkable harness is the LLM "
        "proposer's job (spec 5.5), and the LLM stage has not been run or validated (M6 is blocked). Use "
        "`qedra scan` for the template library.",
        err=True,
    )
    raise typer.Exit(2)


# ---- policies ----------------------------------------------------------------------------------------------------


def _checked(file: Path, tools: Path | None, overlay: Path | None, binding: Path | None) -> object:
    from qedra.core.plx.binding_file import load_binding  # noqa: PLC0415
    from qedra.report.policy import BindingNotFoundError, checked_policy  # noqa: PLC0415

    try:
        return checked_policy(
            file.read_text(),
            tools=json.loads(tools.read_text()) if tools else None,
            overlay=json.loads(overlay.read_text()) if overlay else None,
            binding=load_binding(binding) if binding else None,
        )
    except BindingNotFoundError as e:
        raise typer.BadParameter(str(e)) from e


def _policy_run(  # noqa: PLR0917
    files: list[Path], manifest: Path | None, tools: Path | None, overlay: Path | None, binding: Path | None,
    facts: Path | None, bound: int, out: Path | None, sarif_path: Path | None, loopholes: bool,
) -> None:  # fmt: skip
    from qedra.core.plx.types import CheckedPolicy  # noqa: PLC0415
    from qedra.report import policy as pr  # noqa: PLC0415

    jobs: list[tuple[Path, Path | None, Path | None, Path | None, Path | None]] = []
    if manifest is not None:
        base = manifest.parent
        for e in json.loads(manifest.read_text())["policies"]:
            opts = {k: (base / e[k] if e.get(k) else None) for k in ("tools", "overlay", "binding", "facts")}
            jobs.append((base / e["file"], opts["tools"], opts["overlay"], opts["binding"], opts["facts"]))
    jobs += [(f, tools, overlay, binding, facts) for f in files]
    if not jobs:
        raise typer.BadParameter("give policy files or --manifest")
    root = Path.cwd()
    reports = []
    for f, t, o, b, fa in jobs:
        cp = _checked(f, t, o, b)
        assert isinstance(cp, CheckedPolicy)  # noqa: S101 - _checked returns one
        an = pr.FactsFile.model_validate_json(fa.read_text()).facts() if fa else pr.FactsFile().facts()
        rep = pr.analyse(cp, pr.relpath(f, root), an, n_max=bound, loopholes=loopholes)
        reports.append(rep)
        typer.echo(pr.to_markdown(rep))
        if out is not None:
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{f.stem}.policy.json").write_text(rep.to_json())
            (out / f"{f.stem}.policy.md").write_text(pr.to_markdown(rep))
    if sarif_path is not None:
        sarif_path.write_text(json.dumps(pr.sarif([(r, r.file) for r in reports]), indent=2))
    if any(r.problems for r in reports):
        raise typer.Exit(1)


_Files = Annotated[list[Path] | None, typer.Argument(help="PLX policy files")]
_Manifest = Annotated[Path | None, typer.Option(exists=True, help="JSON list of policies with their schemas")]
_Tools = Annotated[Path | None, typer.Option(exists=True, help="MCP tools or OpenAPI document")]
_Overlay = Annotated[Path | None, typer.Option(exists=True, help="Money/PII overlay for the tool schema")]
_Binding = Annotated[Path | None, typer.Option(exists=True, help="Binding JSON (chain policies)")]
_Facts = Annotated[Path | None, typer.Option(exists=True, help="Rates and allowlists for the analysis")]
_Bound = Annotated[int, typer.Option(help="Prior actions considered for consistency (spec 5.3 default 8)")]
_Out = Annotated[Path | None, typer.Option(help="Directory for JSON and Markdown reports")]
_Sarif = Annotated[Path | None, typer.Option("--sarif", help="Write SARIF 2.1.0 here")]


@policy.command("check")
def policy_check(  # noqa: PLR0917
    files: _Files = None, manifest: _Manifest = None, tools: _Tools = None, overlay: _Overlay = None,
    binding: _Binding = None, facts: _Facts = None, bound: _Bound = 8, out: _Out = None, sarif: _Sarif = None,
) -> None:  # fmt: skip
    """Consistency (contradictions, dead and redundant rules), coverage gaps, and loopholes against stated goals."""
    _policy_run(files or [], manifest, tools, overlay, binding, facts, bound, out, sarif, loopholes=True)


@policy.command("loopholes")
def policy_loopholes(  # noqa: PLR0917
    files: _Files = None, manifest: _Manifest = None, tools: _Tools = None, overlay: _Overlay = None,
    binding: _Binding = None, facts: _Facts = None, bound: _Bound = 8, out: _Out = None, sarif: _Sarif = None,
) -> None:  # fmt: skip
    """Search for call sequences every rule allows that break a stated goal; each one is replayed through Guard."""
    _policy_run(files or [], manifest, tools, overlay, binding, facts, bound, out, sarif, loopholes=True)


@policy.command("draft")
def policy_draft(  # noqa: PLR0917
    sop: Annotated[Path, typer.Option(exists=True, dir_okay=False, help="The SOP document (text or Markdown)")],
    tools: Annotated[Path, typer.Option(exists=True, help="MCP tools or OpenAPI document")],
    tool: Annotated[str, typer.Option(help="The tool the policy is for")],
    overlay: _Overlay = None,
    facts: _Facts = None,
    budget: Annotated[str, typer.Option(help="LLM budget in USD for this draft (rule 13 default 0.50)")] = "0.50",
    out: Annotated[Path | None, typer.Option(help="Write <tool>.draft.plx and the analysis report here")] = None,
    database: Annotated[
        str | None, typer.Option(help="Guard database URL: submit the draft there for approval")
    ] = None,
    requested_by: Annotated[str | None, typer.Option(help="Your user id (needed with --database)")] = None,
) -> None:
    """Draft a PLX policy from an SOP with the LLM, then parse, type-check and analyse it. Never activates it.

    Exit code 0: a valid draft with no analysis problems; 1: valid, with problems; 2: no valid draft."""
    from decimal import Decimal  # noqa: PLC0415

    from qedra.core.drafting.draft import draft_policy  # noqa: PLC0415
    from qedra.core.drafting.model import DraftStatus  # noqa: PLC0415
    from qedra.core.llm.client import client_from_env  # noqa: PLC0415
    from qedra.report import policy as pr  # noqa: PLC0415

    if database is not None and not requested_by:
        raise typer.BadParameter("--requested-by is required with --database")
    tools_doc = json.loads(tools.read_text())
    overlay_doc = json.loads(overlay.read_text()) if overlay else None
    an = pr.FactsFile.model_validate_json(facts.read_text()).facts() if facts else pr.FactsFile().facts()
    client = client_from_env(Decimal(budget))
    res = draft_policy(sop.read_text(), tool=tool, tools=tools_doc, overlay=overlay_doc, client=client, facts=an)
    typer.echo(f"draft status: {res.status.value}   cost: ${res.cost_usd} (budget ${budget})")
    for a in res.attempts:
        typer.echo(f"  {a.prompt} [{a.tier}]: {a.error or 'accepted'}")
    if res.text is not None:
        typer.echo("\n" + res.text)
    if res.report is not None:
        typer.echo(pr.to_markdown(res.report))
    for n in res.notes:
        typer.echo(f"NOTE: {n}")
    if out is not None and res.text is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{tool}.draft.plx").write_text(res.text)
        if res.report is not None:
            (out / f"{tool}.draft.policy.json").write_text(res.report.to_json())
    if database is not None:
        from datetime import UTC, datetime  # noqa: PLC0415

        from qedra.core.drafting.store import DraftStore  # noqa: PLC0415
        from qedra.core.runtime.engine import GuardEngine  # noqa: PLC0415
        from qedra.core.runtime.store import Store, make_engine  # noqa: PLC0415

        assert requested_by is not None  # noqa: S101 - checked above
        store = DraftStore(GuardEngine(Store(make_engine(database))), tools=tools_doc, overlay=overlay_doc)
        did = store.submit(res, requested_by=requested_by, now=datetime.now(UTC))
        typer.echo(f"submitted for approval as draft {did}; a different policy_editor approves it in Guard")
    if res.status is not DraftStatus.VALID:
        raise typer.Exit(2)
    if res.report is not None and res.report.problems:
        raise typer.Exit(1)


@app.command("review")
def review_cmd(  # noqa: PLR0917, PLR0915 - one option per review input
    company: Annotated[str, typer.Option(help="Who the review is for (shown on the cover)")],
    tools: Annotated[Path, typer.Option(exists=True, help="MCP tools or OpenAPI document for the payout tool")],
    policy_file: Annotated[
        Path | None, typer.Option("--policy", exists=True, dir_okay=False, help="An existing PLX policy to review")
    ] = None,
    sop: Annotated[
        Path | None, typer.Option(exists=True, dir_okay=False, help="SOP (text or Markdown): draft the policy from it")
    ] = None,
    controls: Annotated[
        Path | None,
        typer.Option(exists=True, dir_okay=False, help="What the payout system enforces today (with --sop): rules"),
    ] = None,
    tool: Annotated[str | None, typer.Option(help="The payout tool (required with --sop)")] = None,
    overlay: _Overlay = None,
    facts: _Facts = None,
    bound: _Bound = 8,
    budget: Annotated[str, typer.Option(help="LLM budget in USD for drafting from --sop")] = "0.50",
    out: Annotated[Path, typer.Option(help="Directory for review.pdf, review.html and review.json")] = Path(
        "qedra-review"
    ),
    pdf: Annotated[bool, typer.Option(help="Also print the PDF with headless Chrome")] = True,
) -> None:
    """Loophole review for a prospect: draft the policy from their SOP (or take a PLX file), find every way to move
    money past its stated limits, propose and verify fixes, and write a PDF report.

    With --sop and --controls, the SOP's limits become goals and today's controls become the rules, so every
    loophole is a gap between what the company requires and what its payout system enforces.

    Exit code 0: report written; 2: no valid policy (the draft failed or the PLX does not check)."""
    import os  # noqa: PLC0415
    import re  # noqa: PLC0415
    from decimal import Decimal  # noqa: PLC0415

    from qedra.core.plx.parser import PlxSyntaxError  # noqa: PLC0415
    from qedra.core.plx.types import PlxTypeError  # noqa: PLC0415
    from qedra.report import policy as pr  # noqa: PLC0415
    from qedra.review.analysis import review as run_review  # noqa: PLC0415
    from qedra.review.render import PdfError, to_html, to_json, to_pdf  # noqa: PLC0415

    if (policy_file is None) == (sop is None):
        raise typer.BadParameter("give exactly one of --policy or --sop")
    if controls is not None and sop is None:
        raise typer.BadParameter("--controls goes with --sop")
    tools_doc = json.loads(tools.read_text())
    overlay_doc = json.loads(overlay.read_text()) if overlay else None
    facts_file = pr.FactsFile.model_validate_json(facts.read_text()) if facts else pr.FactsFile()
    an = facts_file.facts()
    uncovered: list[str] = []
    ambiguities: list[str] = []
    drafted_by = None
    sop_text = controls_text = None
    if sop is not None:
        from qedra.core.drafting.draft import draft_policy  # noqa: PLC0415
        from qedra.core.drafting.model import DraftStatus  # noqa: PLC0415
        from qedra.core.llm.client import client_from_env, tiers_from_env  # noqa: PLC0415

        if not tool:
            raise typer.BadParameter("--tool is required with --sop")
        sop_text = sop.read_text()
        client = client_from_env(Decimal(budget))
        controls_text = controls.read_text() if controls else None
        res = draft_policy(sop_text, tool=tool, tools=tools_doc, overlay=overlay_doc, client=client, facts=an,
                           n_max=bound, controls=controls_text)  # fmt: skip
        typer.echo(f"draft: {res.status.value}, cost ${res.cost_usd} (budget ${budget})")
        if res.status is not DraftStatus.VALID or res.text is None or res.checked is None:
            for a in res.attempts:
                typer.echo(f"  {a.prompt} [{a.tier}]: {a.error or 'accepted'}", err=True)
            raise typer.Exit(2)
        source, cp = res.text, res.checked
        uncovered, ambiguities = list(res.uncovered), list(res.ambiguities)
        model = tiers_from_env(os.environ)[0]["strong"].model
        drafted_by = f"an LLM ({model}; cost ${res.cost_usd:.4f})"
    else:
        assert policy_file is not None  # noqa: S101 - one of the two is set
        source = policy_file.read_text()
        try:
            cp = pr.checked_policy(source, tools=tools_doc, overlay=overlay_doc)
        except (PlxSyntaxError, PlxTypeError, pr.BindingNotFoundError) as e:
            typer.echo(f"policy does not check: {e}", err=True)
            raise typer.Exit(2) from e
    used = sorted(set(re.findall(r'allowlist\("([^"]+)"\)', source)))
    missing = [f"allowlist {n!r}" for n in used if n not in facts_file.allowlists]
    rv = run_review(cp, source=source, company=company, facts=an, n_max=bound, uncovered=uncovered,
                    ambiguities=ambiguities, missing_facts=missing,
                    sop_excerpt=sop_text[:6000] if sop_text else None,
                    controls_excerpt=controls_text[:4000] if controls_text else None,
                    drafted_by=drafted_by)  # fmt: skip
    out.mkdir(parents=True, exist_ok=True)
    page = to_html(rv)
    (out / "review.html").write_text(page, encoding="utf-8")
    (out / "review.json").write_text(to_json(rv), encoding="utf-8")
    (out / "policy.plx").write_text(source, encoding="utf-8")
    typer.echo(f"{len(rv.loopholes)} loophole(s), {len(rv.findings)} finding(s) in {rv.seconds} s")
    for f in rv.findings:
        fix = "" if f.fix is None else f" [fix {'verified' if f.fix.verified else 'not verified'}]"
        typer.echo(f"  {f.id:6} {f.severity:6} {f.title}{fix}")
    if pdf:
        try:
            to_pdf(page, out / "review.pdf")
            typer.echo(f"wrote {out / 'review.pdf'}")
        except PdfError as e:
            typer.echo(f"PDF not written: {e}", err=True)
    typer.echo(f"wrote {out / 'review.html'} and {out / 'review.json'}")


@sarif_app.command("annotate")
def sarif_annotate(files: Annotated[list[Path], typer.Argument(exists=True, dir_okay=False)]) -> None:
    """Print GitHub workflow annotations (::error file=..,line=..::) for each finding."""
    from qedra.report.annotate import workflow_commands  # noqa: PLC0415

    for f in files:
        for line in workflow_commands(json.loads(f.read_text())):
            typer.echo(line)


@sarif_app.command("merge")
def sarif_merge(
    out: Annotated[Path, typer.Option(help="Merged SARIF file")],
    files: Annotated[list[Path], typer.Argument(exists=True, dir_okay=False)],
) -> None:
    """Merge SARIF files into one document with one run per tool (for a single code-scanning upload)."""
    from qedra.report.annotate import merge  # noqa: PLC0415
    from qedra.report.sarif_schema import errors  # noqa: PLC0415

    doc = merge([json.loads(f.read_text()) for f in files])
    problems = errors(doc)
    if problems:
        typer.echo(f"qedra sarif merge: invalid SARIF: {problems[:3]}", err=True)
        raise typer.Exit(1)
    out.write_text(json.dumps(doc, indent=2))


@sarif_app.command("summary")
def sarif_summary(files: Annotated[list[Path], typer.Argument(exists=True, dir_okay=False)]) -> None:
    """Print a Markdown summary of the findings (for a PR comment or the job summary)."""
    from qedra.report.annotate import summary  # noqa: PLC0415

    typer.echo(summary([json.loads(f.read_text()) for f in files]))


# ---- benchmark ---------------------------------------------------------------------------------------------------


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def bench(
    ctx: typer.Context,
    suite: Annotated[str, typer.Argument(help="contracts | policies | analysis | agents | latency | reproduce")],
) -> None:
    """Run a benchmark harness on the dev split (extra arguments are passed through)."""
    from qedra.bench import (  # noqa: PLC0415
        agent_check,
        analysis_check,
        latency,
        reproduce_all,
        runtime_check,
        verify_check,
    )

    args = list(ctx.args)
    if suite == "contracts":
        code = verify_check.main(args)
    elif suite == "policies":
        code = runtime_check.main()
    elif suite == "analysis":
        code = analysis_check.main()
    elif suite == "agents":
        code = agent_check.main()
    elif suite == "latency":
        sys.argv = ["qedra bench latency", *args]
        latency.main()
        code = 0
    elif suite == "reproduce":
        code = reproduce_all.main(args)
    else:
        raise typer.BadParameter(f"unknown suite {suite!r}")
    raise typer.Exit(code)


if __name__ == "__main__":
    app()
