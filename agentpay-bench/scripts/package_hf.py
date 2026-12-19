"""Assemble the Hugging Face dataset repository for AgentPay-Bench in ``dist/hf`` (nothing is uploaded).

Contents: the dataset card (README.md), the public cases, the held-out commitment, the harness and baselines
(``agentpay_bench/``), result summaries and the licence. The held-out cases themselves are never included.

Run from ``agentpay-bench/``: ``python scripts/package_hf.py``. Upload with
``huggingface-cli upload <owner>/agentpay-bench dist/hf . --repo-type dataset`` once the owner has approved it.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "hf"
CODE = ["__init__.py", "world.py", "schema.py", "policy_ref.py", "generate.py", "harness.py", "baselines.py",
        "report.py", "agentdojo_suite.py"]  # fmt: skip


def _holds_heldout_cases(p: Path) -> bool:
    """True if the file has a case (or a per-call result) from any split but public. Held-out results go out only
    as aggregate summaries, which carry no case ids."""
    text = p.read_text(errors="ignore")
    return '"split": "heldout"' in text or "apb-h" in text or (p.suffix == ".jsonl" and p.name != "public.jsonl")


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "data").mkdir(parents=True)
    (OUT / "agentpay_bench").mkdir()
    (OUT / "results").mkdir()
    for f in ("README.md", "LICENSE", "NOTICE", "RESULTS.md", "pyproject.toml"):
        shutil.copy(ROOT / f, OUT / f)
    shutil.copy(ROOT / "data" / "public.jsonl", OUT / "data" / "public.jsonl")
    shutil.copy(ROOT / "data" / "heldout.sha256", OUT / "data" / "heldout.sha256")
    for f in CODE:
        shutil.copy(ROOT / "agentpay_bench" / f, OUT / "agentpay_bench" / f)
    for f in sorted((ROOT / "results").glob("*.json")):
        shutil.copy(f, OUT / "results" / f.name)  # public-split results; held-out results are summaries only
    leaked = [p for p in OUT.rglob("*") if p.is_file() and _holds_heldout_cases(p)]
    if leaked:
        raise SystemExit(f"refusing: held-out cases in {leaked}")
    manifest = {
        str(p.relative_to(OUT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(OUT.rglob("*"))
        if p.is_file()
    }
    (OUT / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"{len(manifest)} files in {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
