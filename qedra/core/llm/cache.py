"""Response cache (Rule 13): keyed by prompt id and version plus a hash of everything sent.

Only complete, schema-valid responses are stored. A hit costs nothing in this run; the ledger records it as a hit
together with what the original call cost. The cache lives on the analysing machine only (it holds model output about
customer code, see SECURITY.md) and defaults to ``~/.cache/qedra/llm.sqlite`` (``QEDRA_LLM_CACHE`` overrides).
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from qedra.core.llm.pricing import Usage
from qedra.core.llm.providers import Request


def default_path() -> Path:
    env = os.environ.get("QEDRA_LLM_CACHE")
    return Path(env) if env else Path.home() / ".cache" / "qedra" / "llm.sqlite"


def cache_key(prompt_id: str, prompt_version: int, req: Request) -> str:
    material = {"prompt": prompt_id, "version": prompt_version, "request": asdict(req)}
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class ResponseCache:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, prompt TEXT NOT NULL, model TEXT NOT NULL,"
            " text TEXT NOT NULL, usage TEXT NOT NULL, cost_usd TEXT NOT NULL)"
        )
        self._db.commit()

    def get(self, key: str) -> tuple[str, str, Usage, Decimal] | None:
        row = self._db.execute("SELECT model, text, usage, cost_usd FROM responses WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        u: dict[str, Any] = json.loads(row[2])
        return row[0], row[1], Usage(**u), Decimal(row[3])

    def put(self, key: str, prompt: str, *, model: str, text: str, usage: Usage, cost: Decimal) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO responses VALUES (?, ?, ?, ?, ?, ?)",
            (key, prompt, model, text, json.dumps(asdict(usage)), str(cost)),
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()
