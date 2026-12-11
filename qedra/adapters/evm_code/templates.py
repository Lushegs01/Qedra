"""Built-in property templates (spec 6.2), templates-only (no LLM).

Each template is a predicate over the state of the fixture's deployed system, written once in
``solidity/QedraBase.sol``. A template applies when its probe finds the shape it needs (a token, a pair, a lender...)
in the fixture after ``setUp``; one that does not apply is reported as not applicable, never as passing.

The attacker model is the same for every template (D-075, D-077): fresh attacker accounts (an EOA and a contract
that answers every callback but never calls), funded with Ether and with ten times the largest fixture holding of
every token, send any sequence of calls to the fixture's contracts. ``tx.origin`` may be any fixture account without
code (a user tricked into calling the attacker's contract).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Template:
    id: str  # snake_case; Solidity names are test_QEDRA_<id>, invariant_QEDRA_<id>, check_QEDRA_<id>_seq<n>
    family: str
    statement: str  # the property in words, as reported
    predicate: str  # Solidity bool expression over the harness state (QedraBase)
    applies: str  # Solidity bool expression: the template's shape is present in the fixture
    economic: bool
    symbolic: bool  # also checked with Halmos (predicates without snapshot cheatcodes or token funding)
    # Proposed properties (D-096) bring their own harness members (state for snapshots, view functions) and setUp
    # statements that take the snapshots after QEDRA's own initialisation. Library templates use QedraBase only.
    helpers: str = ""
    init: str = ""
    origin: str = "library"  # library | llm


TEMPLATES: tuple[Template, ...] = (
    Template(
        "no_free_lunch",
        "generic",
        "No sequence of attacker transactions leaves an attacker account with more of some tracked asset (Ether or a "
        "fixture token) and less of none while a fixture account ends with less of some tracked asset.",
        "_qFreeLunchHolds(qAttackers)",
        "_qAnyValue()",
        economic=True,
        symbolic=True,
    ),
    Template(
        "ownership_integrity",
        "ownership",
        "No attacker transaction changes the owner() of any fixture contract.",
        "_qOwnerHolds()",
        "_qAnyOwner()",
        economic=False,
        symbolic=True,
    ),
    Template(
        "proxy_implementation_integrity",
        "proxy",
        "No attacker transaction changes the EIP-1967 implementation slot of any fixture proxy.",
        "_qImplHolds()",
        "_qAnyProxy()",
        economic=False,
        symbolic=True,
    ),
    Template(
        "access_control_admin",
        "access_control",
        "No attacker account obtains DEFAULT_ADMIN_ROLE on any fixture AccessControl contract.",
        "_qRolesHold()",
        "_qAnyRoles()",
        economic=False,
        symbolic=True,
    ),
    Template(
        "amm_constant_product",
        "amm",
        "No attacker transaction decreases reserve0 * reserve1 of any fixture pair exposing getReserves().",
        "_qKHolds()",
        "_qAnyPair()",
        economic=True,
        symbolic=True,
    ),
    Template(
        "erc3156_liveness",
        "lending",
        "After any attacker transactions, an honest ERC-3156 borrower that repays amount plus fee can still "
        "flash-borrow one unit from every lender that offered a loan after setUp.",
        "_qFlashHolds()",
        "_qAnyLender()",
        economic=False,
        symbolic=False,
    ),
    Template(
        "erc4626_depositor_protection",
        "vault",
        "After any attacker transactions, an honest deposit of one whole asset unit into any ERC-4626 vault, redeemed "
        "at once, returns at least 99% of it.",
        "_qVaultHolds()",
        "_qAnyVault()",
        economic=True,
        symbolic=False,
    ),
)

BY_ID = {t.id: t for t in TEMPLATES}
