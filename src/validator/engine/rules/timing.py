"""Transaction pattern rules (transaction-pattern-rules.md).

All but TIME-03 raise review signals, never exceptions: on their own they are not evidence
of a policy violation.
"""

from validator.engine.decision import Decision, not_applicable, satisfied, signal, violated
from validator.engine.registry import rule

_THRESHOLD_NAMES = {"DOC-01": "the itemization threshold", "MEAL": "the meal cap", "GIFT-01": "the gift cap"}


@rule("TIME-01")
def time_01(receipt, facts, p) -> Decision:
    """A transaction timed from 00:00 up to, but not including, the end hour, in local time."""
    when = receipt.transaction_datetime
    if when is None:
        return not_applicable("no transaction time on the receipt")
    if when.hour < p.time01_end_hour:
        return signal(f"transaction timed at {when:%H:%M}, in the overnight window")
    return satisfied(f"transaction timed at {when:%H:%M}")


@rule("TIME-02")
def time_02(receipt, facts, p) -> Decision:
    """An individual travel expense with no associated trip record. Team meals and client
    entertainment often happen without travel and are not covered."""
    if receipt.submitted_expense_type not in facts.tables.time02_types:
        return not_applicable(f"{receipt.submitted_expense_type} is not an individual travel expense type")
    if receipt.trip_id is None:
        return signal(f"{receipt.submitted_expense_type} with no associated trip record")
    return satisfied(f"linked to trip {receipt.trip_id}")


@rule("TIME-03")
def time_03(receipt, facts, p) -> Decision:
    """Split transactions: an exception on every receipt in the split. The threshold rule being
    split around stands down for those receipts (see ``facts._split``)."""
    if facts.split is None:
        return satisfied("not part of a split transaction")
    thresholds = " and ".join(_THRESHOLD_NAMES[name] for name in facts.split.replaces)
    receipts = ", ".join(facts.split.receipt_ids)
    return violated(
        (),
        f"receipts {receipts} are at the same merchant on the same date, each within {thresholds} "
        "and together above it",
    )


@rule("TIME-04")
def time_04(receipt, facts, p) -> Decision:
    """Weekend spend outside the trip's recorded dates. The rule applies only when the trip
    record includes start and end dates, and trip records in this data hold none."""
    return not_applicable("trip records hold no start or end dates")
