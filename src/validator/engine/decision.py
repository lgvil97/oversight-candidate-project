"""What a rule returns: exactly one Decision per rule per receipt."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class Outcome(StrEnum):
    NOT_APPLICABLE = "NOT_APPLICABLE"  # the receipt has nothing this rule looks at
    SATISFIED = "SATISFIED"  # the rule applies and the receipt complies
    WAIVED = "WAIVED"  # the rule would be broken, but the right approval is recorded
    VIOLATED = "VIOLATED"  # an exception
    SIGNAL = "SIGNAL"  # a review signal, not an exception
    UNDETERMINED = "UNDETERMINED"  # the rule applies but the receipt lacks what is needed to decide


@dataclass(frozen=True)
class Decision:
    rule_id: str
    outcome: Outcome
    severity: str | None  # set when VIOLATED
    line_ids: tuple[str, ...]  # empty for receipt-scope rules
    because: str  # one plain sentence, shown in the viewer


class _HasLineId(Protocol):
    line_id: str


def line_order(line_id: str) -> tuple:
    """Sort key that puts L2 before L10, so cited lines have one order whatever the input order."""
    return tuple(int(part) if part.isdigit() else part for part in re.split(r"(\d+)", line_id))


def usd(amount) -> str:
    """An amount in USD to the cent, for a decision's sentence."""
    return f"${amount:.2f}"


# A rule function leaves rule_id empty; the engine stamps it, with the catalogue severity.


def satisfied(because: str) -> Decision:
    return Decision("", Outcome.SATISFIED, None, (), because)


def not_applicable(because: str) -> Decision:
    return Decision("", Outcome.NOT_APPLICABLE, None, (), because)


def waived(because: str) -> Decision:
    return Decision("", Outcome.WAIVED, None, (), because)


def signal(because: str) -> Decision:
    return Decision("", Outcome.SIGNAL, None, (), because)


def undetermined(because: str) -> Decision:
    return Decision("", Outcome.UNDETERMINED, None, (), because)


def violated(items: Iterable[_HasLineId], because: str, severity: str | None = None) -> Decision:
    """An exception citing ``items`` (none for a receipt-scope rule).

    ``severity`` is given only by a rule with more than one; otherwise the catalogue's is used.
    """
    line_ids = tuple(sorted({item.line_id for item in items}, key=line_order))
    return Decision("", Outcome.VIOLATED, severity, line_ids, because)
