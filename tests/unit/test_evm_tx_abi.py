"""M8: ABI helpers, transaction decoding and the PLX binding for chain transactions (no node needed)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from qedra.adapters.evm_tx.abi import (
    ERC20_APPROVE,
    ERC20_TRANSFER,
    ERC20_TRANSFER_FROM,
    TRANSFER_TOPIC,
    AbiError,
    Function,
    address,
    revert_reason,
)
from qedra.adapters.evm_tx.decode import ChainCaller, Decoder, ProposedTx, Token
from qedra.core.models.money import Money
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.record import normalize

USDC = "0x" + "a0" * 20
TREASURY = "0x" + "11" * 20
BOB = "0x" + "22" * 20
NOW = datetime(2026, 12, 11, tzinfo=UTC)


def test_known_selectors_and_topic() -> None:
    assert ERC20_TRANSFER.selector == "0xa9059cbb"
    assert ERC20_TRANSFER_FROM.selector == "0x23b872dd"
    assert ERC20_APPROVE.selector == "0x095ea7b3"
    assert TRANSFER_TOPIC == "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


@given(st.integers(min_value=0, max_value=2**256 - 1), st.binary(min_size=20, max_size=20))
def test_encode_decode_round_trip(amount: int, raw: bytes) -> None:
    to = "0x" + raw.hex()
    data = ERC20_TRANSFER.encode(to, amount)
    assert ERC20_TRANSFER.decode_input(data) == (to, amount)


@given(st.integers(min_value=-(2**255), max_value=2**255 - 1))
def test_signed_round_trip(v: int) -> None:
    f = Function.parse("f(int256)")
    assert f.decode_input(f.encode(v)) == (v,)


def test_out_of_range_and_dirty_words_are_refused() -> None:
    with pytest.raises(AbiError):
        Function.parse("f(uint8)").encode(256)
    dirty_address = ERC20_TRANSFER.selector + "ff" * 32 + "00" * 32
    with pytest.raises(AbiError):
        ERC20_TRANSFER.decode_input(dirty_address)
    with pytest.raises(AbiError):
        Function.parse("f(bool)").decode_input(Function.parse("f(bool)").selector + "00" * 31 + "02")
    with pytest.raises(AbiError):
        Function.parse("f(string)")  # dynamic types are refused, never decoded approximately
    with pytest.raises(AbiError):
        ERC20_TRANSFER.decode_input(ERC20_TRANSFER.selector + "00" * 40)  # too short


def test_revert_reasons() -> None:
    msg = b"not operator"
    err = "0x08c379a0" + f"{32:064x}" + f"{len(msg):064x}" + msg.hex().ljust(64, "0")
    assert revert_reason(err) == "not operator"
    assert revert_reason("0x4e487b71" + f"{0x11:064x}") == "panic 0x11"
    assert revert_reason("0x") == "reverted without a reason"
    assert revert_reason("0xdeadbeef").startswith("custom error 0xdeadbeef")
    assert revert_reason("0x08c379a0" + "ff" * 64).startswith("custom error")  # malformed: never raises
    assert revert_reason(None) == "reverted without a reason"


def test_addresses_are_canonical_and_validated() -> None:
    assert address("0x" + "AB" * 20) == "0x" + "ab" * 20
    with pytest.raises(AbiError):
        address("0x1234")


def _tx(**kw: object) -> ProposedTx:
    base: dict[str, object] = {"chain_id": 31337, "from": TREASURY, "to": USDC, "nonce": 0}
    return ProposedTx.model_validate(base | kw)


def test_erc20_transfer_is_decoded_to_typed_money() -> None:
    dec = Decoder(tokens=(Token(USDC, "USDC"),))
    tx = _tx(data=ERC20_TRANSFER.encode(BOB, 1_500_000_000))
    a = dec.action(tx, ChainCaller("acme", "bot"), NOW)
    assert a.arguments == {"function": "transfer", "token": "USDC", "recipient": BOB, "amount": 1_500_000_000}
    binding = dec.binding("anvil", {"treasury": "USDC"})
    rec = normalize(a, binding, NOW)
    assert rec.fields["amount"].minor == 1_500_000_000
    assert rec.fields["amount"].cur == "USDC"
    assert rec.tx["to"] == USDC
    cp = check(parse_one('policy p for chain "anvil" { deny "big" when call.amount > 1_000 USDC  allow when true }'),
               binding)  # fmt: skip
    assert cp is not None


def test_unknown_calls_keep_only_their_selector_and_plain_eth_transfers_are_named() -> None:
    dec = Decoder(tokens=(Token(USDC, "USDC"),))
    caller = ChainCaller("acme", "bot")
    other = dec.action(_tx(to=BOB, data="0xdeadbeef" + "00" * 32), caller, NOW)
    assert other.arguments == {"function": "0xdeadbeef", "token": ""}
    eth = dec.action(_tx(to=BOB, value_wei=10**18), caller, NOW)
    assert eth.arguments["function"] == "transfer_eth"
    create = dec.action(_tx(to=None, data="0x6080"), caller, NOW)
    assert create.arguments["function"] == "create"
    malformed = dec.action(_tx(data=ERC20_TRANSFER.selector + "00" * 10), caller, NOW)
    assert malformed.arguments["token"] == ""  # judged on simulated effects only


def test_registered_contract_functions_are_named() -> None:
    swap = Function.parse("swap(address,address,uint256,uint256)")
    dec = Decoder(functions={TREASURY: (swap,)})
    a = dec.action(_tx(to=TREASURY, data=swap.encode(BOB, USDC, 1, 0)), ChainCaller("acme", "bot"), NOW)
    assert a.arguments["function"] == "swap"


def test_proposals_are_validated() -> None:
    with pytest.raises(ValueError, match="address"):
        _tx(to="0x12")
    with pytest.raises(ValueError, match="hex"):
        _tx(data="0xabc")
    with pytest.raises(ValueError, match="integer"):
        _tx(value_wei=1.5)  # money is never a float
    with pytest.raises(ValueError, match="nonce"):
        ProposedTx.model_validate({"chain_id": 1, "from": TREASURY, "to": USDC})  # no nonce: no dedup key


def test_multi_token_binding_takes_the_currency_from_the_token_field() -> None:
    usdt = "0x" + "b0" * 20
    dec = Decoder(tokens=(Token(USDC, "USDC"), Token(usdt, "USDT")))
    b = dec.binding("anvil", {})
    a = dec.action(_tx(to=usdt, data=ERC20_TRANSFER.encode(BOB, 7)), ChainCaller("acme", "bot"), NOW)
    assert normalize(a, b, NOW).fields["amount"].cur == "USDT"
    assert Money.from_minor(7, "USDT").minor == 7
