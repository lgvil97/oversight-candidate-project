"""Alcohol rules (meals-and-entertainment-policy.md and regional-addendum.md).

Which rule governs is decided once, in ``facts.alcohol_regime``, by one decision table:

    APAC employee                                   -> REG-01 (never reimbursable)
    merchant is not a restaurant, bar or hotel      -> ALC-03 (retail: never reimbursable)
    Client Entertainment with two or more attendees -> ALC-02 (permitted; per-attendee cap)
    anything else                                   -> ALC-01 (no entertainment context)

Each rule below is violated only when it is the governing rule, so at most one alcohol
exception can be raised on a receipt. The others say which rule governs instead.
"""

from validator.engine.decision import Decision, not_applicable, satisfied, usd, violated
from validator.engine.registry import rule


def _alcohol(facts):
    return [item for item in facts.items if item.category == "alcohol"]


def _stands_down(facts) -> Decision:
    if facts.alcohol_regime is None:
        return not_applicable("no alcohol on the receipt")
    reasons = {
        "REG-01": "REG-01 governs alcohol for APAC employees",
        "ALC-03": "ALC-03 governs alcohol bought from a merchant that is not a restaurant, bar or hotel",
        "ALC-02": "ALC-02 governs: the alcohol is permitted and is checked against the per-attendee cap",
        "ALC-01": "ALC-01 governs: the alcohol was served on the premises without an entertainment context",
    }
    return not_applicable(reasons[facts.alcohol_regime])


@rule("ALC-01")
def alc_01(receipt, facts, p) -> Decision:
    """Alcohol is reimbursable only on a Client Entertainment receipt with two or more attendees."""
    if facts.alcohol_regime == "ALC-01":
        if receipt.submitted_expense_type not in facts.tables.alc01_permitted_types:
            why = f"alcohol on a receipt declared as {receipt.submitted_expense_type}"
        elif facts.attendees is None:
            why = "alcohol on a receipt with no attendee count recorded"
        else:
            why = f"alcohol with an attendee count of {facts.attendees}, below {p.alc01_min_attendees}"
        return violated(_alcohol(facts), why)
    if facts.alcohol_regime == "ALC-02":
        return satisfied(f"Client Entertainment with {facts.attendees} attendees recorded")
    return _stands_down(facts)


@rule("ALC-02")
def alc_02(receipt, facts, p) -> Decision:
    """Where ALC-01 permits alcohol, it is capped per attendee: the alcohol total divided by the count."""
    if facts.alcohol_regime != "ALC-02":
        return _stands_down(facts)
    alcohol = _alcohol(facts)
    per_attendee = sum(item.amount_usd for item in alcohol) / facts.attendees
    if per_attendee > p.alc02_per_attendee_usd:
        return violated(alcohol, f"alcohol of {usd(per_attendee)} per attendee is above the cap")
    return satisfied(f"alcohol of {usd(per_attendee)} per attendee is within the cap")


@rule("ALC-03")
def alc_03(receipt, facts, p) -> Decision:
    """Retail alcohol is never reimbursable, regardless of business context."""
    if facts.alcohol_regime != "ALC-03":
        return _stands_down(facts)
    return violated(_alcohol(facts), f"alcohol bought at merchant category {receipt.mcc}, which is retail")


@rule("REG-01")
def reg_01(receipt, facts, p) -> Decision:
    """Alcohol is never reimbursable for APAC-entity employees. Replaces ALC-01, ALC-02 and ALC-03."""
    if facts.alcohol_regime != "REG-01":
        return _stands_down(facts)
    return violated(_alcohol(facts), "alcohol on an APAC employee's receipt")
