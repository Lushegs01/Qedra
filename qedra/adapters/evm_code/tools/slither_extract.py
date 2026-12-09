"""Extract structural facts from a project with Slither's Python API. Prints one JSON document to stdout.

Runs INSIDE the sandbox with the Slither venv's interpreter (/opt/slither/bin/python), not with QEDRA's: it must
import nothing from qedra and is excluded from QEDRA's own lint/type gates (it targets Slither's untyped API).
Output is facts only (what Slither believes), never verdicts. Known IR gaps are in docs/TOOLCHAIN_LIMITS.md (S-*).

Slither's state_read/state_written do NOT see storage touched by Yul `sstore`/`sload`, and low_level_calls does NOT
see a Yul `delegatecall`/`call` (S-1, S-2). So every function also reports the Yul builtins it reaches (transitively
through internal calls), and `facts_complete` is false whenever any storage or call builtin is reachable: consumers
must treat such a function's read/write/call sets as a lower bound, never as exhaustive. Any reachable inline
assembly (even with no recognised builtin) also clears `facts_complete` (S-3).
"""

import json
import sys

from slither import Slither
from slither.slithir.operations import HighLevelCall, InternalCall, LowLevelCall, SolidityCall

YUL_STORAGE = {"sstore", "sload", "tstore", "tload"}
YUL_CALLS = {"call", "callcode", "delegatecall", "staticcall", "create", "create2", "selfdestruct"}


def _names(xs):
    return sorted({x.name for x in xs})


def _reachable(f, seen=None):
    """f plus every function it reaches through internal calls (incl. modifiers), each once."""
    seen = set() if seen is None else seen
    if f in seen:
        return seen
    seen.add(f)
    for m in getattr(f, "modifiers", []):
        _reachable(m, seen)
    for node in f.nodes:
        for ir in node.irs:
            if isinstance(ir, InternalCall) and ir.function is not None:
                _reachable(ir.function, seen)
    return seen


def _fn(f):
    reach = _reachable(f)
    yul = set()
    asm = any(g.contains_assembly for g in reach)
    internal = set()
    high = set()
    low = set()
    for g in reach:
        for node in g.nodes:
            for ir in node.irs:
                if isinstance(ir, SolidityCall):
                    name = ir.function.name.split("(")[0]
                    if name in YUL_STORAGE or name in YUL_CALLS:
                        yul.add(name)
                elif isinstance(ir, InternalCall) and ir.function is not None and g is f:
                    internal.add(ir.function.canonical_name)
                elif isinstance(ir, HighLevelCall):
                    high.add(f"{getattr(ir.destination, 'name', ir.destination)}.{ir.function_name}")
                elif isinstance(ir, LowLevelCall):
                    low.add(f"{getattr(ir.destination, 'name', ir.destination)}.{ir.function_name}")
    return {
        "signature": f.solidity_signature,
        "full_name": f.full_name,
        "canonical_name": f.canonical_name,
        "declared_in": f.contract_declarer.name,
        "visibility": f.visibility,
        "view": f.view,
        "pure": f.pure,
        "payable": f.payable,
        "is_constructor": f.is_constructor,
        "is_fallback": f.is_fallback,
        "is_receive": f.is_receive,
        "modifiers": [m.name for m in f.modifiers],
        "state_read": _names(f.all_state_variables_read()),
        "state_written": _names(f.all_state_variables_written()),
        "condition_state_read": _names(f.all_conditional_state_variables_read()),
        "internal_calls": sorted(internal),
        "high_level_calls": sorted(high),
        "low_level_calls": sorted(low),
        "yul_builtins": sorted(yul),
        "reaches_assembly": asm,
        # S-3: Slither rewrites `sstore(CONST, v)` as a write to the constant CONST and emits no sstore builtin,
        # so yul_builtins alone can miss assembly storage access. Any reachable assembly makes the facts partial.
        "facts_complete": not yul and not asm,
    }


def main(target):
    sl = Slither(target)
    contracts = []
    for c in sl.contracts:
        src = c.source_mapping.filename.relative if c.source_mapping else ""
        if not src.startswith("src/"):
            continue
        contracts.append(
            {
                "name": c.name,
                "file": src,
                "kind": "interface" if c.is_interface else ("library" if c.is_library else "contract"),
                "is_abstract": c.is_abstract,
                "linearization": [x.name for x in [c, *c.inheritance]],
                "state_variables": [
                    {"name": v.name, "type": str(v.type), "constant": v.is_constant, "immutable": v.is_immutable}
                    for v in c.state_variables_ordered
                ],
                "functions": [
                    _fn(f) for f in c.functions if not f.is_shadowed and not f.name.startswith("slitherConstructor")
                ],
            }
        )
    json.dump({"schema": "qedra.slither_facts/1", "contracts": contracts}, sys.stdout, indent=1, sort_keys=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
