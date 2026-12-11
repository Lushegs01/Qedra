"""Per-run LLM budgets (Rule 13): a call starts only if its worst-case cost still fits.

The worst case is exact for output (``max_tokens`` is a hard cap enforced by the API) and an upper bound for input
(counted with the provider's token counter, or bounded by the UTF-8 byte count). So a run that obeys
:meth:`Budget.reserve` cannot spend past its ceiling. If a provider ever bills more than the bound, the budget is
marked overrun and refuses every later call; the overrun is reported, never hidden.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


class BudgetExhausted(RuntimeError):  # noqa: N818 - reads as a state, like StopIteration
    """The next call could exceed the run's ceiling. Callers report the work as UNKNOWN (budget_exhausted)."""


@dataclass
class Budget:
    ceiling: Decimal
    spent: Decimal = Decimal(0)
    overrun: bool = False
    refused: int = 0  # calls not started because they might not fit
    _reserved: Decimal = field(default=Decimal(0), repr=False)

    def __post_init__(self) -> None:
        if self.ceiling < 0:
            raise ValueError("a budget ceiling cannot be negative")

    @property
    def remaining(self) -> Decimal:
        return self.ceiling - self.spent - self._reserved

    def reserve(self, worst_case: Decimal) -> Decimal:
        if self.overrun:
            self.refused += 1
            raise BudgetExhausted("an earlier call cost more than its bound; no further calls are made")
        if worst_case > self.remaining:
            self.refused += 1
            raise BudgetExhausted(
                f"next call may cost up to ${worst_case:.4f}; ${self.remaining:.4f} of ${self.ceiling} left"
            )
        self._reserved += worst_case
        return worst_case

    def settle(self, reserved: Decimal, actual: Decimal) -> None:
        self._reserved -= reserved
        self.spent += actual
        if actual > reserved or self.spent > self.ceiling:
            self.overrun = True
