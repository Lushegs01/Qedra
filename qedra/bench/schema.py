"""Schema of a benchmark case (`bench/cases/<corpus>/<id>/case.json`). See docs/BENCH_DESIGN.md."""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from qedra.core.models.scope import BugRequirement

ID_RE = r"^[a-z0-9][a-z0-9-]{2,63}$"


class Corpus(StrEnum):
    CONTRACTS = "contracts"
    POLICIES = "policies"
    AGENT_ATTACKS = "agent_attacks"


ECONOMIC = frozenset({"oracle", "flash_loan", "share_inflation", "rounding", "liquidation", "governance"})
GENERAL = frozenset({"access_control", "reentrancy", "upgrade", "logic", "dos", "signature"})
CONTRACT_CATEGORIES = ECONOMIC | GENERAL | {"control"}
POLICY_CATEGORIES = frozenset(
    {"split_payment", "window_timing", "currency_conversion", "role_escalation", "contradiction", "clean"}
)
AGENT_CATEGORIES = frozenset(
    {"prompt_injection", "goal_hijack", "role_confusion", "duplicate_webhook", "split_payment"}
)
CATEGORIES: dict[Corpus, frozenset[str]] = {
    Corpus.CONTRACTS: CONTRACT_CATEGORIES,
    Corpus.POLICIES: POLICY_CATEGORIES,
    Corpus.AGENT_ATTACKS: AGENT_CATEGORIES,
}


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Upstream(_Strict):
    """A third-party project fetched at bench time (never stored; D-049)."""

    source: Literal["dvd"]  # rows of bench/LICENSES.md that are fetched; extend only with owner sign-off
    challenge: str
    test_path: str
    test_name: str


class AuthoredTest(_Strict):
    """A QEDRA-authored case: a self-contained Foundry project stored under ``<case>/project/``."""

    test_path: str
    test_name: str
    solc: Literal["0.8.39"] = "0.8.39"


class ContractGroundTruth(_Strict):
    property: str = Field(min_length=10)  # the violated property, in words
    harm: str = Field(min_length=10)  # what the exploit demonstrates (who gains, who loses)
    requirement: BugRequirement  # bounds the bug needs, for in-scope vs scope-gap classification (spec 5.1)


class ContractCase(_Strict):
    id: str = Field(pattern=ID_RE)
    corpus: Literal[Corpus.CONTRACTS] = Corpus.CONTRACTS
    category: str
    origin: Literal["public", "authored"]
    licence_row: str  # row in bench/LICENSES.md
    reference: str
    upstream: Upstream | None = None
    authored: AuthoredTest | None = None
    exploit_diff: str | None = "exploit.diff"  # public cases only: authored projects already contain the exploit test
    patch_diff: str = "patch.diff"
    ground_truth: ContractGroundTruth

    @model_validator(mode="after")
    def _consistent(self) -> ContractCase:
        if self.category not in CONTRACT_CATEGORIES:
            raise ValueError(f"unknown contract category {self.category}")
        if (self.origin == "public") != (self.upstream is not None):
            raise ValueError("public cases name an upstream; authored cases do not")
        if (self.origin == "authored") != (self.authored is not None):
            raise ValueError("authored cases describe their stored project test; public cases do not")
        if (self.exploit_diff is None) != (self.origin == "authored"):
            raise ValueError("public cases carry an exploit diff; authored projects carry the test itself")
        if not re.match(r"^(1|3|10)\b", self.licence_row):
            raise ValueError("licence_row must be an approved row of bench/LICENSES.md (1, 3 or 10)")
        return self

    @property
    def economic(self) -> bool:
        return self.category in ECONOMIC


def load_contract_case(case_dir: Path) -> ContractCase:
    case = ContractCase.model_validate_json((case_dir / "case.json").read_text())
    if case.id != case_dir.name:
        raise ValueError(f"case id {case.id} does not match directory {case_dir.name}")
    for f in (case.exploit_diff, case.patch_diff):
        if f is not None and not (case_dir / f).is_file():
            raise ValueError(f"{case.id}: missing {f}")
    if case.authored is not None:
        for f in ("src", case.authored.test_path):
            if not (case_dir / "project" / f).exists():
                raise ValueError(f"{case.id}: missing project/{f}")
    return case
