"""EXC-01, checked over every combination of severities, signals and undetermined rules."""

import itertools

import pytest

from validator.engine.decision import Decision, Outcome
from validator.engine.disposition import disposition

SEVERITIES = ["critical", "high", "medium", "low"]


def powerset(values):
    return itertools.chain.from_iterable(itertools.combinations(values, n) for n in range(len(values) + 1))


@pytest.mark.parametrize(
    "sevs, sig, und", list(itertools.product(powerset(SEVERITIES), [False, True], [False, True]))
)
def test_disposition(sevs, sig, und):
    decisions = [Decision(f"X-{n:02d}", Outcome.VIOLATED, sev, (), "") for n, sev in enumerate(sevs)]
    if sig:
        decisions.append(Decision("S-01", Outcome.SIGNAL, None, (), ""))
    if und:
        decisions.append(Decision("U-01", Outcome.UNDETERMINED, None, (), ""))
    # Outcomes that never move a disposition.
    decisions += [
        Decision("N-01", Outcome.NOT_APPLICABLE, None, (), ""),
        Decision("N-02", Outcome.SATISFIED, None, (), ""),
        Decision("N-03", Outcome.WAIVED, None, (), ""),
    ]
    if set(sevs) & {"critical", "high", "medium"}:
        expected = "flag"
    elif sevs or sig or und:
        expected = "review"
    else:
        expected = "pass"
    assert disposition(decisions) == expected
    assert disposition(reversed(decisions)) == expected
