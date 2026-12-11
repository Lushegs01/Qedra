"""Turn a proposed transaction into an ``Action`` (spec 7.1), and build the PLX binding its rules are checked against.

What reaches the rules is the transaction itself and, for a call Guard can decode, its decoded arguments. Nothing the
agent says about the transaction is an input (spec 8.4 applies on-chain too).

Decoded fields (``call.<name>`` in PLX):

* ``function``: the function name when the selector is known (an ERC20 call or a registered contract function),
  ``"transfer_eth"`` for a plain value transfer, ``"create"`` for a deployment, else the raw selector;
* ``token`` / ``recipient`` / ``amount``: set for ERC20 ``transfer``, ``transferFrom`` and ``approve`` on a
  registered token (``recipient`` is the spender for ``approve``). ``token`` is ``""`` otherwise, so rules can test it.

The effects that matter for money (balance changes, invariants) come from simulation, never from decoding: a call
Guard cannot decode is still judged on what it does.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from qedra.adapters.evm_tx.abi import (
    ERC20_APPROVE,
    ERC20_TRANSFER,
    ERC20_TRANSFER_FROM,
    AbiError,
    Function,
    address,
)
from qedra.core.models.action import Action, ActionKind, Actor, ActorKind, ChainTxTarget, Provenance
from qedra.core.models.context import UserFacts
from qedra.core.models.money import asset
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import Binding, FieldKind, FieldSpec


class ProposedTx(BaseModel):
    """An unsigned transaction an agent wants signed. ``nonce`` is required: it is the on-chain dedup key."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    chain_id: StrictInt = Field(ge=1)
    from_: str = Field(alias="from")
    to: str | None = None
    value_wei: StrictInt = Field(default=0, ge=0)
    data: str = "0x"
    nonce: StrictInt = Field(ge=0)
    gas: StrictInt | None = Field(default=None, ge=21_000)

    @field_validator("from_", "to")
    @classmethod
    def _addr(cls, v: str | None) -> str | None:
        return None if v is None else address(v)

    @field_validator("data")
    @classmethod
    def _hex(cls, v: str) -> str:
        if not v.startswith("0x") or len(v) % 2:
            raise ValueError("data must be 0x-prefixed hex of whole bytes")
        int(v[2:] or "0", 16)
        return v.lower()

    def rpc(self) -> dict[str, Any]:
        """The fields as JSON-RPC ``eth_sendTransaction`` takes them."""
        out: dict[str, Any] = {"from": self.from_, "value": hex(self.value_wei), "data": self.data,
                               "nonce": hex(self.nonce), "chainId": hex(self.chain_id)}  # fmt: skip
        if self.to is not None:
            out["to"] = self.to
        if self.gas is not None:
            out["gas"] = hex(self.gas)
        return out


@dataclass(frozen=True)
class Token:
    address: str
    asset: str  # a QEDRA asset code, e.g. "USDC"; its decimals must match the token's

    def __post_init__(self) -> None:
        object.__setattr__(self, "address", address(self.address))
        asset(self.asset)


@dataclass(frozen=True)
class ChainCaller:
    tenant: str
    agent_id: str
    user: UserFacts | None = None
    agent_kind: ActorKind = ActorKind.AGENT
    session_id: str | None = None
    framework: str | None = None


@dataclass(frozen=True)
class Decoder:
    """Decodes calls to registered tokens and contracts. Unknown calls keep only their selector."""

    tokens: tuple[Token, ...] = ()
    functions: Mapping[str, tuple[Function, ...]] = field(default_factory=dict)  # contract address -> functions

    def arguments(self, tx: ProposedTx) -> dict[str, Any]:
        out: dict[str, Any] = {"function": _fn_name(tx), "token": ""}
        if tx.to is None or len(tx.data) < 10:
            return out
        tok = next((t for t in self.tokens if t.address == tx.to), None)
        if tok is not None:
            for fn, rcpt in ((ERC20_TRANSFER, 0), (ERC20_TRANSFER_FROM, 1), (ERC20_APPROVE, 0)):
                if tx.data[:10] == fn.selector:
                    try:
                        args = fn.decode_input(tx.data)
                    except AbiError:
                        return out  # malformed calldata: judged on simulated effects only
                    amount = args[-1]
                    if not isinstance(amount, int):  # unreachable for uint256; never trust it silently
                        return out
                    out.update(function=fn.name, token=tok.asset, recipient=str(args[rcpt]), amount=amount)
                    return out
        for fn in self.functions.get(tx.to, ()):
            if tx.data[:10] == fn.selector:
                out["function"] = fn.name
        return out

    def action(self, tx: ProposedTx, caller: ChainCaller, now: datetime) -> Action:
        roles = caller.user.roles if caller.user else frozenset()
        return Action(
            id=str(uuid.uuid4()),
            kind=ActionKind.CHAIN_TX,
            tenant=caller.tenant,
            actor=Actor(
                id=caller.agent_id,
                kind=caller.agent_kind,
                roles=roles,
                on_behalf_of=caller.user.id if caller.user else None,
            ),
            target=ChainTxTarget.model_validate(
                {
                    "chain_id": tx.chain_id,
                    "to": tx.to,
                    "from": tx.from_,
                    "nonce": tx.nonce,
                    "value_wei": tx.value_wei,
                    "data": tx.data,
                }
            ),
            arguments=self.arguments(tx),
            timestamp=now,
            provenance=Provenance(session_id=caller.session_id, framework=caller.framework),
        )

    def binding(self, chain: str, accounts: Mapping[str, str]) -> Binding:
        """The fields above, typed. ``accounts`` maps a watched account name to its asset (for ``balance_change``)."""
        assets = frozenset(t.asset for t in self.tokens)
        fields: dict[str, FieldSpec] = {
            "function": FieldSpec(FieldKind.STR),
            "token": FieldSpec(FieldKind.STR),
            "recipient": FieldSpec(FieldKind.STR, required=False),
        }
        if assets:
            fields["amount"] = FieldSpec(
                FieldKind.MONEY, required=False, assets=assets, currency_field="token" if len(assets) > 1 else None
            )
        return Binding(TargetKind.CHAIN, chain, fields, accounts=dict(accounts))


def _fn_name(tx: ProposedTx) -> str:
    if tx.to is None:
        return "create"
    if len(tx.data) <= 2:
        return "transfer_eth"
    return tx.data[:10]
