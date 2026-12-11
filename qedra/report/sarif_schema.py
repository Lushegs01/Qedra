"""SARIF 2.1.0 validation against the official OASIS schema.

The schema is fetched from a pinned commit and checked against a pinned SHA-256; it is cached outside the repository
and never committed (its licence is the OASIS IPR policy, not an open-source licence; D-121).
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from pathlib import Path
from typing import Any

import jsonschema

COMMIT = "1742a253eb654bf8a4ed7c60eaef7412b2c23553"
URL = f"https://raw.githubusercontent.com/oasis-tcs/sarif-spec/{COMMIT}/sarif-2.1/schema/sarif-schema-2.1.0.json"
SHA256 = "c3b4bb2d6093897483348925aaa73af03b3e3f4bd4ca38cef26dcb4212a2682e"


class SchemaUnavailableError(RuntimeError):
    pass


def _cache() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "qedra" / f"sarif-schema-2.1.0-{SHA256[:12]}.json"


def schema() -> dict[str, Any]:
    """The pinned schema; downloaded once. A hash mismatch or a failed download raises (never validates vacuously)."""
    f = _cache()
    if f.is_file():
        data = f.read_bytes()
    else:
        try:
            with urllib.request.urlopen(URL, timeout=30) as r:
                data = r.read()
        except OSError as e:
            raise SchemaUnavailableError(f"could not fetch the SARIF schema: {e}") from e
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SchemaUnavailableError("SARIF schema hash mismatch")
    if not f.is_file():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    out: dict[str, Any] = json.loads(data)
    return out


def errors(doc: dict[str, Any]) -> list[str]:
    """Schema violations of ``doc`` (empty = valid SARIF 2.1.0)."""
    v = jsonschema.Draft7Validator(schema())
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in v.iter_errors(doc)]
