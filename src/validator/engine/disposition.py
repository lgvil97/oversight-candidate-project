"""EXC-01: the disposition is computed from the decisions, never judged."""

from collections.abc import Iterable
from typing import Literal

from validator.engine.decision import Decision, Outcome

_FLAG_SEVERITIES = {"critical", "high", "medium"}


def disposition(decisions: Iterable[Decision]) -> Literal["flag", "review", "pass"]:
    """Any exception at critical, high or medium gives flag. Otherwise a low exception, a
    review signal, or a rule that could not be decided gives review. Otherwise pass."""
    result = "pass"
    for decision in decisions:
        if decision.outcome == Outcome.VIOLATED and decision.severity in _FLAG_SEVERITIES:
            return "flag"
        if decision.outcome in (Outcome.VIOLATED, Outcome.SIGNAL, Outcome.UNDETERMINED):
            result = "review"
    return result
