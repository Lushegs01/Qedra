"""The composite Action and workflows must parse as YAML (a stray `: ` in a plain scalar broke PR #2's run)."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FILES = [ROOT / "action.yml", *sorted((ROOT / ".github" / "workflows").glob("*.yml"))]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_yaml_parses(path: Path) -> None:
    doc = yaml.safe_load(path.read_text())
    assert isinstance(doc, dict)


def test_action_inputs_have_descriptions() -> None:
    doc = yaml.safe_load((ROOT / "action.yml").read_text())
    for name, spec in doc["inputs"].items():
        assert isinstance(spec.get("description"), str), name
        assert spec["description"], name
