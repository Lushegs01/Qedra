"""Lexical checks on Solidity that a language model wrote (D-096, D-099).

Model-written code runs inside QEDRA's harnesses, where Foundry cheatcodes are reachable. A property that could
write state, or an attack that could prank a privileged account or mint itself tokens, would produce verdicts about
something other than the customer's code. Two layers stop that:

* the compiler: property code is compiled inside ``view`` functions, so any state write (including through cheatcodes
  that are not ``view``) is a compile error; attack code runs in a separate contract that inherits nothing;
* these checks, which reject the obvious routes to cheatcodes and inline assembly before anything is compiled.

The lexical layer is a filter, not a sandbox: deliberately obfuscated code could evade it (documented as V-1 in
docs/TOOLCHAIN_LIMITS.md). Every finding is still a runnable test a person can read, and the benchmark only counts a
finding the case's own fix repairs.
"""

from __future__ import annotations

import re

from qedra.adapters.evm_code.llm_inputs import strip_comments


class GuardError(ValueError):
    """The code is rejected before compilation; the message is fed back to the model."""


_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_STRING = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'")
_ADDR_LITERAL = re.compile(r"0x[0-9a-fA-F]{40}\b")

# Never allowed in model-written code.
_ALWAYS = frozenset(
    {
        "assembly",
        "hevm",
        "cheats",
        "Vm",
        "VmSafe",
        "HEVM_ADDRESS",
        "VM_ADDRESS",
        "CHEATCODE_ADDRESS",
        "CONSOLE",
        "console",
        "console2",
        "import",
        "pragma",
        "deal",
        "hoax",
        "startHoax",
        "prank",
        "startPrank",
        "changePrank",
        "skip",
        "rewind",
        "makeAddr",
        "makeAddrAndKey",
        "deployCode",
        "deployCodeTo",
        "uint160",
        "bytes20",
        "stdstore",
        "StdStorage",
    }
)
# Additionally forbidden in property code (expressions and view helper bodies).
_PROPERTY_ONLY = frozenset(
    {"function", "contract", "modifier", "library", "interface", "new", "selfdestruct", "delegatecall", "emit"}
)


def _code_only(src: str) -> tuple[str, list[str]]:
    """Comments removed, string literals blanked (returned separately)."""
    text = strip_comments(src)
    strings = _STRING.findall(text)
    return _STRING.sub('""', text), strings


def _check_common(src: str, *, allow_vm_load: bool) -> str:
    code, strings = _code_only(src)
    for s in strings:
        low = s.lower()
        if "cheat" in low or "hevm" in low:
            raise GuardError(f"string literal {s[:40]} is not allowed")
    if _ADDR_LITERAL.search(code):
        raise GuardError("hard-coded 20-byte address literals are not allowed; use the fixture's variables")
    for m in _IDENT.finditer(code):
        word = m.group(0)
        if word in _ALWAYS:
            raise GuardError(f"`{word}` is not allowed")
        if word == "vm":
            after = code[m.end() :].lstrip()
            if not (allow_vm_load and re.match(r"\.\s*load\s*\(", after)):
                raise GuardError("cheatcodes are not allowed" + (" (except vm.load)" if allow_vm_load else ""))
    return code


def _balanced(code: str) -> None:
    depth = 0
    for ch in code:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                raise GuardError("unbalanced braces")
    if depth != 0:
        raise GuardError("unbalanced braces")


def property_expression(expr: str) -> str:
    """A single view expression (predicate, applies, snapshot value)."""
    if not expr.strip():
        raise GuardError("empty expression")
    code = _check_common(expr, allow_vm_load=True)
    if any(c in code for c in ";{}"):
        raise GuardError("an expression may not contain ';', '{' or '}'")
    for m in _IDENT.finditer(code):
        if m.group(0) in _PROPERTY_ONLY:
            raise GuardError(f"`{m.group(0)}` is not allowed in a property")
    return strip_comments(expr).strip()


def property_body(body: str) -> str:
    """The statements of a parameterless view helper."""
    code = _check_common(body, allow_vm_load=True)
    _balanced(code)
    for m in _IDENT.finditer(code):
        if m.group(0) in _PROPERTY_ONLY:
            raise GuardError(f"`{m.group(0)}` is not allowed in a property helper")
    if "return" not in code:
        raise GuardError("a helper body must return a value")
    return strip_comments(body).strip()


def attack_code(src: str, *, what: str) -> str:
    """Attack statements, runner functions or helper contracts: no cheatcodes, no assembly, balanced braces."""
    code = _check_common(src, allow_vm_load=False)
    _balanced(code)
    if re.search(r"\bcontract\s+Qedra", code):
        raise GuardError(f"{what}: contract names starting with Qedra are reserved")
    return strip_comments(src).strip()
