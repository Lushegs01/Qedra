"""Render a ``Review`` as a self-contained HTML page (A4 print layout) and, through headless Chrome, as a PDF.

The HTML has no external assets: fonts fall back to the system's, the QEDRA mark is inline SVG, so the file renders the
same offline and in any browser. Chrome is only needed for the PDF.
"""

from __future__ import annotations

import html
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from qedra.review.analysis import Finding, Review

MARK = '<svg viewBox="0 0 100 100" class="mark" aria-hidden="true"><path d="M0 0H100V91.6L62.55 54.15L54.2 62.5L91.7 100H0Z" fill="currentColor"/></svg>'  # noqa: E501 - one SVG path
SEV_LABEL = {"high": "High", "medium": "Medium", "low": "Low", "info": "Note"}
GOAL_LABEL = {
    "loophole": ("Broken", "bad"),
    "no_loophole_within_bound": ("Holds", "good"),
    "unknown": ("Inconclusive", "warn"),
    "prose_only": ("Not checkable", "warn"),
}

CSS = """
@page { size: A4; margin: 18mm 17mm 20mm 17mm;
  @bottom-left { content: "QEDRA payout policy loophole review"; font: 7.5pt Inter, system-ui, sans-serif;
    color: #75746c; }
  @bottom-right { content: counter(page) " / " counter(pages); font: 7.5pt Inter, system-ui, sans-serif;
    color: #75746c; } }
@page :first { margin: 0; @bottom-left { content: none; } @bottom-right { content: none; } }
* { box-sizing: border-box; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { margin: 0; font-family: Inter, "SF Pro Text", "Segoe UI", system-ui, -apple-system, sans-serif; color: #0c0c0c;
  font-size: 9.6pt; line-height: 1.5; font-feature-settings: "tnum" 1; background: #fff; }
h1, h2, h3 { letter-spacing: -0.02em; line-height: 1.2; margin: 0; }
h2 { font-size: 15pt; margin: 0 0 4mm; padding-top: 1mm; }
h3 { font-size: 11pt; }
p { margin: 0 0 2.6mm; }
code, pre { font-family: "JetBrains Mono", "SF Mono", Menlo, Consolas, monospace; font-size: 8.2pt;
  font-variant-ligatures: none; font-feature-settings: "liga" 0, "calt" 0; }
.mark { width: 26px; height: 26px; }
.brand { display: inline-flex; align-items: center; gap: 9px; font-weight: 600; font-size: 19px;
  letter-spacing: -0.04em; }
/* cover */
.cover { height: 297mm; background: #0c0c0c; color: #f6f5f1; padding: 22mm 20mm; display: flex; flex-direction: column;
  page-break-after: always; }
.cover .kicker { margin-top: 48mm; color: #c8f366; font-size: 9pt; letter-spacing: 0.16em; text-transform: uppercase;
  font-weight: 600; }
.cover h1 { font-size: 34pt; margin-top: 5mm; letter-spacing: -0.035em; max-width: 150mm; font-weight: 600; }
.cover .for { font-size: 15pt; margin-top: 7mm; color: #f6f5f1; }
.cover .meta { margin-top: 3mm; color: #a9a8a0; font-size: 9.5pt; }
.stats { margin-top: auto; display: grid; grid-template-columns: repeat(4, 1fr); border-top: 1px solid #33332f; }
.stat { padding: 6mm 4mm 0 0; }
.stat b { display: block; font-size: 26pt; font-weight: 600; letter-spacing: -0.03em; line-height: 1.05; }
.stat span { color: #a9a8a0; font-size: 8.5pt; }
.stat.hot b { color: #c8f366; }
.conf { margin-top: 9mm; color: #75746c; font-size: 8pt; }
/* body */
section { page-break-before: always; }
section.flow { page-break-before: auto; margin-top: 9mm; }
.lead { font-size: 11pt; line-height: 1.5; margin-bottom: 5mm; }
.box { border: 1px solid #e1e0d9; border-radius: 8px; padding: 4.5mm 5mm; background: #fdfdfb; margin-bottom: 4mm; }
.verdict { border-left: 4px solid #0c0c0c; }
.verdict.bad { border-left-color: #c03a2b; } .verdict.good { border-left-color: #1d7a4c; }
.verdict p { color: #0c0c0c; }
table { width: 100%; border-collapse: collapse; margin: 2mm 0 3mm; }
th { text-align: left; font-weight: 600; font-size: 8pt; color: #57564f; text-transform: uppercase;
  letter-spacing: 0.05em; border-bottom: 1px solid #0c0c0c; padding: 1.6mm 2mm 1.6mm 0; }
td { border-bottom: 1px solid #e1e0d9; padding: 1.8mm 2mm 1.8mm 0; vertical-align: top; }
.pill { display: inline-block; padding: 0.3mm 2.2mm; border-radius: 99px; font-size: 7.6pt; font-weight: 600;
  white-space: nowrap; }
.bad { color: #c03a2b; } .pill.bad, .pill.high { background: #f9e5e1; color: #c03a2b; }
.good { color: #1d7a4c; } .pill.good { background: #e2f1e6; color: #1d7a4c; }
.warn { color: #8f5500; } .pill.warn, .pill.medium { background: #faefd9; color: #8f5500; }
.pill.low, .pill.info { background: #eeede7; color: #57564f; }
.finding { border: 1px solid #e1e0d9; border-radius: 8px; padding: 5mm; margin-bottom: 5mm; break-inside: avoid; }
.finding.big { break-inside: auto; }
.finding header { display: flex; align-items: baseline; gap: 3mm; margin-bottom: 2.5mm; }
.finding .fid, td.fid { font-family: "JetBrains Mono", Menlo, monospace; font-size: 8pt; color: #75746c;
  white-space: nowrap; }
.steps td.dec { font-weight: 600; }
.total { font-weight: 600; margin: 1mm 0 3mm; }
.fix { background: #f6f5f1; border-radius: 6px; padding: 3.5mm 4mm; margin-top: 3mm; }
.fix pre { white-space: pre-wrap; word-break: break-word; margin: 1.5mm 0; }
.small { font-size: 8pt; color: #57564f; }
.code { border: 1px solid #e1e0d9; border-radius: 6px; padding: 3mm 0; background: #fdfdfb; }
.code .ln { display: flex; }
.code .n { width: 10mm; text-align: right; padding-right: 3mm; color: #a9a8a0; flex: none; }
.code .t { white-space: pre-wrap; word-break: break-word; }
.sop { white-space: pre-wrap; font-size: 8.6pt; color: #33332f; }
ul { margin: 0 0 3mm; padding-left: 5mm; } li { margin-bottom: 1.2mm; }
"""


def _e(s: object) -> str:
    return html.escape(str(s), quote=True)


def _pill(text: str, cls: str) -> str:
    return f'<span class="pill {cls}">{_e(text)}</span>'


def _date(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%d %B %Y")


def _finding(f: Finding) -> str:
    out = [f'<div class="finding{" big" if len(f.steps) > 6 else ""}">', "<header>",
           f'<span class="fid">{_e(f.id)}</span>', _pill(SEV_LABEL[f.severity], f.severity),
           f"<h3>{_e(f.title)}</h3>", "</header>", f"<p>{_e(f.detail)}</p>"]  # fmt: skip
    if f.rule_text:
        out.append(f"<p><code>{_e(f.rule_text)}</code></p>")
    if f.steps:
        cols = [name for name, _ in f.steps[0].fields]
        out.append('<table class="steps"><thead><tr><th>Step</th><th>Time</th><th>Actor (role)</th>')
        out += [f"<th>{_e(c)}</th>" for c in cols]
        out.append("<th>Guard decision</th></tr></thead><tbody>")
        for s in f.steps:
            vals = dict(s.fields)
            dec_cls = {"ALLOW": "bad", "HOLD": "warn"}.get(s.decision, "")
            out.append(f"<tr><td>{s.index}</td><td>+{s.t_seconds}s</td><td>{_e(s.actor)}"
                       f"{f' ({_e(s.role)})' if s.role else ''}</td>")  # fmt: skip
            out += [f"<td>{_e(vals.get(c, ''))}</td>" for c in cols]
            out.append(f'<td class="dec {dec_cls}">{_e(s.decision)}</td></tr>')
        out.append("</tbody></table>")
        for t in f.totals:
            out.append(f'<p class="total">{_e(t)}, all allowed.</p>')
        if f.replayed is not None:
            out.append(f'<p class="small">Replayed through the QEDRA runtime with the same decisions: '
                       f"{'yes' if f.replayed else 'no'}. Values such as account ids are the solver's placeholders; "
                       "any real accounts with the same shape behave the same way.</p>")  # fmt: skip
    if f.fix is not None:
        badge = {True: _pill("Verified fix", "good"), False: _pill("Not sufficient", "bad"),
                 None: _pill("Unverified", "warn")}[f.fix.verified]  # fmt: skip
        out.append(f'<div class="fix"><b>Recommended rule</b> {badge}<pre>{_e(f.fix.rule)}</pre>'
                   f'<span class="small">{_e(f.fix.detail)}.</span></div>')  # fmt: skip
    if f.assumptions:
        out.append('<p class="small" style="margin-top:2mm">Assumptions: ' + _e("; ".join(f.assumptions)) + ".</p>")
    out.append("</div>")
    return "".join(out)


def to_html(r: Review) -> str:
    loops = r.loopholes
    verified = sum(1 for f in loops if f.fix and f.fix.verified)
    contradictions = sum(f.kind in {"contradiction", "nothing_allowed"} for f in r.findings)
    checkable = [g for g in r.goals if g.status != "prose_only"]
    holds = [g for g in r.goals if g.status == "no_loophole_within_bound"]
    hot = "hot" if loops else ""
    cover = f"""
<div class="cover">
  <div class="brand">{MARK}<span>qedra</span></div>
  <div class="kicker">Payout policy loophole review</div>
  <h1>Can your payout rules be gamed?</h1>
  <div class="for">Prepared for {_e(r.company)}</div>
  <div class="meta">{_date(r.generated_at)} &middot; policy <code>{_e(r.policy_name)}</code> &middot; {_e(r.target)}</div>
  <div class="stats">
    <div class="stat {hot}"><b>{len(loops)}</b><span>loophole{"s" if len(loops) != 1 else ""} found</span></div>
    <div class="stat"><b>{verified}/{len(loops)}</b><span>with a solver-verified fix</span></div>
    <div class="stat"><b>{contradictions}</b><span>rule{"s" if contradictions != 1 else ""} that never take effect</span></div>
    <div class="stat"><b>{len(holds)}/{len(checkable)}</b><span>stated limits that hold</span></div>
  </div>
  <div class="conf">Confidential. Prepared for {_e(r.company)} only. Findings are concrete examples produced by an SMT
  solver and replayed through the QEDRA runtime; "holds" always means "no loophole within the stated bound", never
  "safe".</div>
</div>"""  # noqa: E501
    if loops:
        lead = (f"We found <b>{len(loops)}</b> way{'s' if len(loops) != 1 else ''} to move money past limits your "
                "policy states, using only payments every rule allows. Each comes with the exact sequence of payments "
                f"and a recommended rule; {verified} of {len(loops)} fixes were re-checked by the solver and close the "
                "loophole.")  # fmt: skip
        verdict_cls = "bad"
    elif checkable:
        lead = ("Within the bounds checked, no sequence of allowed payments breaks the limits your policy states. "
                "The remaining findings are about rules that do not take effect and gaps between the SOP and what can "
                "be enforced.")  # fmt: skip
        verdict_cls = "good"
    else:
        lead = "Your policy states no machine-checkable limits, so no loophole search could run. See the gaps below."
        verdict_cls = ""
    draft_note = (
        '<div class="box" style="border-color:#e8c98f;background:#fdf8ee"><p style="margin:0"><b>Check the rules '
        "first.</b> The rules in Appendix A were drafted from your controls description by "
        f"{_e(r.drafted_by)}. A finding is only as accurate as those rules: confirm they match what your payout "
        "system enforces before acting on it.</p></div>"
        if r.drafted_by
        else ""
    )
    goal_rows = "".join(
        f"<tr><td>{g.line}</td><td>{_e(g.text)}</td><td>{_pill(*GOAL_LABEL.get(g.status, (g.status, 'info')))}</td>"
        f'<td class="small">{_e(g.summary)}</td></tr>'
        for g in r.goals
    )
    sev_rows = "".join(
        f"<tr><td>{_pill(SEV_LABEL[s], s)}</td><td>{r.count(s)}</td></tr>" for s in ("high", "medium", "low", "info")
    )
    index_rows = "".join(
        f'<tr><td class="fid">{_e(f.id)}</td><td>{_pill(SEV_LABEL[f.severity], f.severity)}</td><td>{_e(f.title)}</td></tr>'  # noqa: E501
        for f in r.findings
    )
    summary = f"""
<section style="page-break-before:auto">
  <h2>Summary</h2>
  <div class="box verdict {verdict_cls}"><p class="lead" style="margin:0">{lead}</p></div>
  {draft_note}
  <h3 style="margin-top:6mm">Limits checked</h3>
  <p class="small">Each limit the policy states is a goal. The solver searched every sequence of payments up to the
  stated length for one that the rules allow but that breaks the limit.</p>
  <table><thead><tr><th style="width:12mm">Line</th><th>Limit</th><th style="width:28mm">Result</th>
  <th style="width:48mm">Detail</th></tr></thead><tbody>{goal_rows or '<tr><td colspan="4">No limits stated.</td></tr>'}</tbody></table>
  <div style="display:grid;grid-template-columns:45mm 1fr;gap:8mm;margin-top:5mm">
    <div><h3>Findings by severity</h3><table><tbody>{sev_rows}</tbody></table></div>
    <div><h3>All findings</h3><table><tbody>{index_rows or "<tr><td>None.</td></tr>"}</tbody></table></div>
  </div>
</section>"""  # noqa: E501
    details = "".join(_finding(f) for f in r.findings)
    source_lines = "".join(
        f'<div class="ln"><span class="n">{i}</span><span class="t">{_e(line) or " "}</span></div>'
        for i, line in enumerate(r.policy_source.splitlines(), 1)
    )
    drafted = (
        f"<p>The policy was drafted from the SOP by {_e(r.drafted_by)}, then parsed and type-checked against the "
        "payout tool's schema. Drafting is the only step that uses a language model; everything after it, including "
        "every finding in this report, comes from the solver and the runtime.</p>"
        if r.drafted_by
        else "<p>The policy below was supplied as written; no language model was used.</p>"
    )
    method = f"""
<section>
  <h2>Findings in detail</h2>
  {details or "<p>No findings.</p>"}
</section>
<section>
  <h2>Method and limits</h2>
  {drafted}
  <ul>
    <li><b>Loophole search.</b> Each stated limit (a <code>goal</code> with an <code>ensure</code> condition) is
    encoded with the rules in the Z3 SMT solver over a bounded sequence of payments. A loophole is reported only after
    the sequence has been decoded into real payment requests and replayed through the QEDRA runtime with the same
    decisions.</li>
    <li><b>Verified fixes.</b> The recommended rule enforces the broken limit before a payment runs. The review adds it
    to the policy and repeats the search; "verified" means no loophole remains within the same bound.</li>
    <li><b>Rule consistency.</b> Every rule is checked for whether it can ever change a decision, within
    {r.bound_rules} prior payments.</li>
    <li><b>Bounds.</b> "Holds" means "no loophole within N payments", not "safe": longer sequences were not searched.
    Rules over currency conversion assume fresh rates within the stated range.</li>
    <li><b>Not covered.</b> Whether the policy matches your intent (a limit nobody wrote down cannot be checked),
    compromised credentials or approvers, provider-side failures, and anything outside the payout tool analysed.</li>
  </ul>
  <p class="small">QEDRA {_e(r.qedra_version)}, analysis time {r.seconds} s, generated {_e(r.generated_at)}.</p>
  <h2 style="margin-top:8mm">Appendix A: the policy as analysed</h2>
  <div class="code"><code>{source_lines}</code></div>
  {f'<h2 style="margin-top:8mm">Appendix B: SOP as supplied</h2><div class="box sop">{_e(r.sop_excerpt)}</div>' if r.sop_excerpt else ""}
  {f'<h2 style="margin-top:8mm">Appendix C: controls as supplied</h2><div class="box sop">{_e(r.controls_excerpt)}</div>' if r.controls_excerpt else ""}
</section>"""  # noqa: E501
    return (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Payout policy loophole review: '
        f"{_e(r.company)}</title><style>{CSS}</style></head><body>{cover}{summary}{method}</body></html>"
    )


def to_json(r: Review) -> str:
    return json.dumps({"schema": "qedra.review/1", **asdict(r)}, indent=2)


def find_chrome() -> str | None:
    for env in ("QEDRA_CHROME", "CHROME_PATH", "CHROME_BIN"):
        if (p := os.environ.get(env)) and Path(p).exists():
            return p
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge"):
        if p := shutil.which(name):
            return p
    mac = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    return str(mac) if mac.exists() else None


class PdfError(RuntimeError):
    pass


def to_pdf(html_text: str, out: Path, chrome: str | None = None, timeout_s: float = 120) -> None:
    """Print ``html_text`` to ``out`` with headless Chrome (or Chromium/Edge)."""
    exe = chrome or find_chrome()
    if exe is None:
        raise PdfError("no Chrome, Chromium or Edge found; set QEDRA_CHROME to its path (the HTML report is written)")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "review.html"
        src.write_text(html_text, encoding="utf-8")
        cmd = [exe, "--headless", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
               f"--user-data-dir={tmp}/profile", f"--print-to-pdf={out.resolve()}", src.as_uri()]  # fmt: skip
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)  # noqa: S603
        except (OSError, subprocess.TimeoutExpired) as e:
            raise PdfError(f"Chrome could not print the report: {e}") from e
    if res.returncode != 0 or not out.exists() or out.stat().st_size == 0:
        raise PdfError(f"Chrome could not print the report (exit {res.returncode}): {res.stderr.strip()[-400:]}")
