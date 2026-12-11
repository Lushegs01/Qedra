"""The small slice of the Solidity ABI Guard needs: selectors, static-argument encoding and decoding, revert data.

Only static types are supported (``address``, ``bool``, ``uintN``, ``intN``, ``bytes32``). Anything else is refused
with ``AbiError`` rather than decoded approximately: a call Guard cannot decode is still simulated and judged on its
effects, it simply carries no decoded arguments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from Crypto.Hash import keccak

_STATIC = re.compile(r"^(address|bool|bytes32|u?int(8|16|24|32|40|48|56|64|72|80|88|96|104|112|120|128|136|144|152|160"
                     r"|168|176|184|192|200|208|216|224|232|240|248|256)?)$")  # fmt: skip
_SIG = re.compile(r"^([A-Za-z_$][A-Za-z0-9_$]*)\(([^()]*)\)$")
_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")


class AbiError(ValueError):
    pass


def keccak256(data: bytes) -> bytes:
    h = keccak.new(digest_bits=256)
    h.update(data)
    return h.digest()


def address(v: str) -> str:
    """Canonical (lower-case) form of an address; rejects anything that is not 20 bytes of hex."""
    if not isinstance(v, str) or not _ADDRESS.match(v):
        raise AbiError(f"not an address: {v!r}")
    return v.lower()


@dataclass(frozen=True, slots=True)
class Function:
    name: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...] = ()

    @classmethod
    def parse(cls, signature: str, outputs: tuple[str, ...] = ()) -> Function:
        m = _SIG.match(signature.replace(" ", ""))
        if not m:
            raise AbiError(f"not a function signature: {signature!r}")
        inputs = tuple(t for t in m.group(2).split(",") if t)
        for t in (*inputs, *outputs):
            if not _STATIC.match(t):
                raise AbiError(f"unsupported ABI type {t!r} (static types only)")
        return cls(m.group(1), inputs, outputs)

    @property
    def signature(self) -> str:
        return f"{self.name}({','.join(self.inputs)})"

    @property
    def selector(self) -> str:
        return "0x" + keccak256(self.signature.encode()).hex()[:8]

    def encode(self, *args: object) -> str:
        if len(args) != len(self.inputs):
            raise AbiError(f"{self.signature}: expected {len(self.inputs)} arguments, got {len(args)}")
        return self.selector + "".join(_encode(t, a) for t, a in zip(self.inputs, args, strict=True))

    def decode_input(self, data: str) -> tuple[object, ...]:
        raw = _hex_bytes(data)
        if raw[:4].hex() != self.selector[2:]:
            raise AbiError("selector mismatch")
        return _decode_words(self.inputs, raw[4:])

    def decode_output(self, data: str) -> tuple[object, ...]:
        return _decode_words(self.outputs, _hex_bytes(data))


def _hex_bytes(data: str) -> bytes:
    if not isinstance(data, str) or not data.startswith("0x") or len(data) % 2:
        raise AbiError("not 0x-prefixed hex")
    try:
        return bytes.fromhex(data[2:])
    except ValueError as e:
        raise AbiError("not hex") from e


def _bits(t: str) -> int:
    digits = t.lstrip("uint")
    return int(digits) if digits else 256


def _encode(t: str, v: object) -> str:
    if t == "address":
        return address(str(v))[2:].rjust(64, "0")
    if t == "bool":
        if not isinstance(v, bool):
            raise AbiError("bool expected")
        return f"{int(v):064x}"
    if t == "bytes32":
        b = _hex_bytes(str(v))
        if len(b) != 32:
            raise AbiError("bytes32 expected")
        return b.hex()
    if not isinstance(v, int) or isinstance(v, bool):
        raise AbiError(f"{t}: integer expected")
    n = _bits(t)
    if t.startswith("uint"):
        if not 0 <= v < 2**n:
            raise AbiError(f"{t}: out of range")
        return f"{v:064x}"
    if not -(2 ** (n - 1)) <= v < 2 ** (n - 1):
        raise AbiError(f"{t}: out of range")
    return f"{v % 2**256:064x}"


def _decode_words(types: tuple[str, ...], raw: bytes) -> tuple[object, ...]:
    if len(raw) < 32 * len(types):
        raise AbiError("data too short for the declared types")
    out: list[object] = []
    for i, t in enumerate(types):
        w = raw[32 * i : 32 * (i + 1)]
        n = int.from_bytes(w, "big")
        if t == "address":
            if n >> 160:
                raise AbiError("dirty address word")
            out.append("0x" + w[12:].hex())
        elif t == "bool":
            if n > 1:
                raise AbiError("dirty bool word")
            out.append(n == 1)
        elif t == "bytes32":
            out.append("0x" + w.hex())
        elif t.startswith("uint"):
            if n >> _bits(t):
                raise AbiError(f"{t}: dirty word")
            out.append(n)
        else:
            v = n - 2**256 if n >> 255 else n
            b = _bits(t)
            if not -(2 ** (b - 1)) <= v < 2 ** (b - 1):
                raise AbiError(f"{t}: dirty word")
            out.append(v)
    return tuple(out)


# ---- ERC20 and revert data ------------------------------------------------------------------------------------------

ERC20_TRANSFER = Function.parse("transfer(address,uint256)", ("bool",))
ERC20_TRANSFER_FROM = Function.parse("transferFrom(address,address,uint256)", ("bool",))
ERC20_APPROVE = Function.parse("approve(address,uint256)", ("bool",))
ERC20_BALANCE_OF = Function.parse("balanceOf(address)", ("uint256",))
TRANSFER_TOPIC = "0x" + keccak256(b"Transfer(address,address,uint256)").hex()

_ERROR_STRING = "0x" + keccak256(b"Error(string)").hex()[:8]  # 0x08c379a0
_PANIC = "0x" + keccak256(b"Panic(uint256)").hex()[:8]  # 0x4e487b71


def revert_reason(data: object) -> str:
    """Human-readable revert reason from revert data; never raises (an undecodable reason is shown as raw hex)."""
    if not isinstance(data, str) or not data.startswith("0x") or len(data) <= 2:
        return "reverted without a reason"
    try:
        raw = _hex_bytes(data)
        if data[:10] == _ERROR_STRING and len(raw) >= 68:
            offset = int.from_bytes(raw[4:36], "big")
            if 4 + offset + 32 <= len(raw):
                length = int.from_bytes(raw[4 + offset : 36 + offset], "big")
                if 36 + offset + length <= len(raw):
                    return raw[36 + offset : 36 + offset + length].decode("utf-8", errors="replace")
        if data[:10] == _PANIC and len(raw) == 36:
            return f"panic 0x{int.from_bytes(raw[4:], 'big'):02x}"
    except AbiError:
        pass
    return f"custom error {data[:10]} ({len(data) // 2 - 1} bytes)"
