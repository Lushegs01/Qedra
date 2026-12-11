"""``@guarded("transfer_funds")``: the Python enforcement point (spec 8.2).

The wrapped function runs only after Guard ALLOWs the call. Every other outcome raises, so an agent framework that
ignores return values still cannot treat a blocked call as done:

* ``GuardDeniedError``: denied (rule, default deny, invalid call, unavailable facts, engine error);
* ``GuardHeldError``: held for approval; ``wrapper.execute_approved(action_id)`` runs it once approved;
* ``GuardDuplicateError``: a retry of a call already decided with the same idempotency key. It is not executed
  again (spec 5.4); the caller should ask the provider for the original transfer's status.

Arguments are bound by the function's signature, so positional and keyword calls are checked the same way.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, ParamSpec, Protocol, TypeVar

from qedra.adapters.payments.guard import Caller, Check, GuardService, Verdict

P = ParamSpec("P")
R = TypeVar("R")
R_co = TypeVar("R_co", covariant=True)


class GuardError(Exception):
    def __init__(self, check: Check, message: str) -> None:
        super().__init__(message)
        self.check = check


class GuardDeniedError(GuardError):
    pass


class GuardHeldError(GuardError):
    @property
    def action_id(self) -> str:
        return self.check.action_id

    @property
    def required_roles(self) -> frozenset[str]:
        return self.check.required_roles


class GuardDuplicateError(GuardError):
    @property
    def original_action_id(self) -> str:
        return self.check.duplicate_of or self.check.action_id


class Guarded(Protocol[P, R_co]):
    tool: str

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R_co: ...

    def execute_approved(self, action_id: str) -> R_co: ...


def guarded(
    tool: str, *, service: GuardService, caller: Caller | Callable[[], Caller]
) -> Callable[[Callable[P, R]], Guarded[P, R]]:
    """Guard ``fn`` as tool ``tool``. ``caller`` may be a fixed identity or a function returning the current one."""

    def deco(fn: Callable[P, R]) -> Guarded[P, R]:
        sig = inspect.signature(fn)

        def who() -> Caller:
            return caller() if callable(caller) else caller

        def run(c: Caller, action_id: str, arguments: dict[str, Any]) -> R:
            try:
                out = fn(**arguments)  # type: ignore[call-arg]  # arguments came from binding fn's own signature
            except Exception as e:
                service.record_execution(c.tenant, action_id, ok=False, detail=type(e).__name__)
                raise
            service.record_execution(c.tenant, action_id, ok=True)
            return out

        @functools.wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            c = who()
            bound = sig.bind(*args, **kwargs)
            arguments = dict(bound.arguments)
            chk = service.check(tool, arguments, c)
            if chk.duplicate_of is not None:
                raise GuardDuplicateError(chk, f"{tool}: retry of action {chk.duplicate_of}; not executed again")
            if chk.verdict is Verdict.HOLD:
                raise GuardHeldError(chk, f"{tool}: held for approval by {sorted(chk.required_roles)}")
            if chk.verdict is not Verdict.ALLOW:
                raise GuardDeniedError(chk, f"{tool}: denied ({chk.reason})")
            return run(c, chk.action_id, arguments)

        def execute_approved(action_id: str) -> R:
            c = who()
            released_tool, arguments = service.release(c.tenant, action_id, actor=c.agent_id)
            if released_tool != tool:
                raise ValueError(f"action {action_id} is a {released_tool} call, not {tool}")
            return run(c, action_id, arguments)

        wrapper.tool = tool  # type: ignore[attr-defined]
        wrapper.execute_approved = execute_approved  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return deco
