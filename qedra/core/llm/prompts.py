"""Versioned prompts (spec section 13): one file per prompt version, frozen by hash in ``prompts/MANIFEST.json``.

A prompt file ``prompts/<id>.v<N>.md`` has three sections, each introduced by a line ``## system``, ``## user-static``
or ``## user``. Placeholders are ``{{name}}``; rendering fails on a missing or unused variable. Changing a file without
bumping its version fails the manifest test, so a run's prompt hashes identify exactly what the model was asked
(needed for the frozen M12 run).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel

PROMPT_DIR = Path(__file__).parent / "prompts"
MANIFEST = PROMPT_DIR / "MANIFEST.json"
_FILE = re.compile(r"^(?P<id>[a-z][a-z0-9_]*)\.v(?P<version>\d+)\.md$")
_SECTION = re.compile(r"^## (system|user-static|user)\s*$", re.MULTILINE)
_VAR = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")


class PromptError(ValueError):
    pass


@dataclass(frozen=True)
class Prompt:
    id: str
    version: int
    system: str
    user_static: str
    user: str
    sha256: str

    @property
    def variables(self) -> frozenset[str]:
        return frozenset(_VAR.findall(self.system + self.user_static + self.user))

    def render(self, values: dict[str, str]) -> tuple[str, str, str]:
        missing = self.variables - values.keys()
        extra = values.keys() - self.variables
        if missing or extra:
            raise PromptError(f"{self.id}.v{self.version}: missing {sorted(missing)}, unused {sorted(extra)}")

        def sub(text: str) -> str:
            return _VAR.sub(lambda m: values[m.group(1)], text)

        return sub(self.system), sub(self.user_static), sub(self.user)


def parse(path: Path) -> Prompt:
    m = _FILE.match(path.name)
    if m is None:
        raise PromptError(f"bad prompt file name {path.name}")
    raw = path.read_text()
    parts = _SECTION.split(raw)
    sections: dict[str, str] = {}
    for name, body in zip(parts[1::2], parts[2::2], strict=True):
        if name in sections:
            raise PromptError(f"{path.name}: section {name} twice")
        sections[name] = body.strip("\n")
    if "system" not in sections or "user" not in sections:
        raise PromptError(f"{path.name}: needs '## system' and '## user' sections")
    return Prompt(
        id=m["id"],
        version=int(m["version"]),
        system=sections["system"],
        user_static=sections.get("user-static", ""),
        user=sections["user"],
        sha256=hashlib.sha256(raw.encode()).hexdigest(),
    )


@cache
def load(prompt_id: str) -> Prompt:
    """The version of ``prompt_id`` the manifest names."""
    manifest = json.loads(MANIFEST.read_text())
    entry = manifest.get(prompt_id)
    if entry is None:
        raise PromptError(f"prompt {prompt_id} is not in the manifest")
    p = parse(PROMPT_DIR / f"{prompt_id}.v{entry['version']}.md")
    if p.sha256 != entry["sha256"]:
        raise PromptError(f"{prompt_id}.v{p.version} changed since it was frozen; bump its version")
    return p


def all_files() -> list[Path]:
    return sorted(PROMPT_DIR.glob("*.md"))


# ---- output schemas -------------------------------------------------------------------------------------------------

# Keywords structured outputs is asked to honour. Constraints (lengths, patterns, bounds) are dropped from the schema
# sent to the model and enforced by pydantic on the parsed result instead (D-094).
SCHEMA_KEYWORDS = frozenset(
    {"type", "properties", "required", "additionalProperties", "items", "enum", "description", "anyOf", "const"}
)


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON schema with references inlined, every object closed, and every property required."""
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(defs[node["$ref"].split("/")[-1]])
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k == "properties":
                out[k] = {name: walk(s) for name, s in v.items()}
            elif k in SCHEMA_KEYWORDS:
                out[k] = walk(v)
        if out.get("type") == "object":
            out["additionalProperties"] = False
            out["required"] = sorted(out.get("properties", {}))
        return out

    return walk(raw)  # type: ignore[no-any-return]
