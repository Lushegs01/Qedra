"""SARIF → GitHub workflow annotations and a Markdown summary (for PR comments and the job summary).

Annotations work on every repository; code-scanning upload of the SARIF may need GitHub Advanced Security on
private repositories, so the Action does both.
"""

from __future__ import annotations

from typing import Any

_LEVEL = {"error": "error", "warning": "warning", "note": "notice"}


def _escape(s: str, *, prop: bool = False) -> str:
    s = s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return s.replace(":", "%3A").replace(",", "%2C") if prop else s


def _results(doc: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [(run["tool"]["driver"]["name"], r) for run in doc.get("runs", []) for r in run.get("results", [])]


def workflow_commands(doc: dict[str, Any]) -> list[str]:
    out = []
    for tool, r in _results(doc):
        level = _LEVEL.get(r.get("level", "note"))
        if level is None:  # level "none": PROVEN / pass results are not annotated
            continue
        loc = (r.get("locations") or [{}])[0].get("physicalLocation", {})
        f = loc.get("artifactLocation", {}).get("uri", "")
        line = loc.get("region", {}).get("startLine", 1)
        title = f"{tool}: {r['ruleId']}"
        out.append(f"::{level} file={_escape(f, prop=True)},line={line},title={_escape(title, prop=True)}::"
                   f"{_escape(r['message']['text'])}")  # fmt: skip
    return out


def summary(docs: list[dict[str, Any]]) -> str:
    rows = [(tool, r) for d in docs for tool, r in _results(d)]
    errors = [x for x in rows if x[1].get("level") == "error"]
    notes = [x for x in rows if x[1].get("level") == "note"]
    lines = ["## QEDRA", ""]
    if errors:
        lines.append(f"**{len(errors)} finding(s)** that QEDRA reproduced or replayed:")
        lines.append("")
        for tool, r in errors:
            loc = (r.get("locations") or [{}])[0].get("physicalLocation", {})
            where = f"{loc.get('artifactLocation', {}).get('uri', '?')}:{loc.get('region', {}).get('startLine', 1)}"
            lines.append(f"- **{r['ruleId']}** ({tool}) at `{where}`: {r['message']['text'][:600]}")
    else:
        lines.append("No VIOLATED property, contradiction or loophole found.")
    if notes:
        lines += ["", f"{len(notes)} UNKNOWN result(s): not proven, not safe. See the job artifacts for details."]
    lines += ["", "_UNKNOWN never means safe. PROVEN results hold only within the scope stated in the report._", ""]
    return "\n".join(lines)


def merge(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """One SARIF document with one run per tool (code scanning rejects several runs of one tool in an upload)."""
    runs: dict[str, dict[str, Any]] = {}
    for d in docs:
        for run in d.get("runs", []):
            drv = run["tool"]["driver"]
            tgt = runs.setdefault(drv["name"], {"tool": {"driver": {**drv, "rules": []}}, "results": []})
            ids = [r["id"] for r in tgt["tool"]["driver"]["rules"]]
            for rule in drv.get("rules", []):
                if rule["id"] not in ids:
                    tgt["tool"]["driver"]["rules"].append(rule)
                    ids.append(rule["id"])
            for res in run.get("results", []):
                tgt["results"].append({**res, "ruleIndex": ids.index(res["ruleId"])})
    return {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0", "runs": list(runs.values())}
