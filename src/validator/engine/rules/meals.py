"""Meal rules (meals-and-entertainment-policy.md).

The definitions MEAL-01 gives (meal receipt, meal spend, per person, per day, domestic or
international) are worked out once in the facts; see ``facts._meal_basics`` and ``facts._meal_day``.
"""

from validator.engine.decision import Decision, not_applicable, satisfied, undetermined, usd, violated
from validator.engine.registry import rule


def meal_cap(rule_id: str, receipt, facts) -> Decision:
    """The daily meal cap, shared by MEAL-01, REG-02 and REG-03. Only the rule that governs the
    employee's entity can be violated; it is raised on every meal receipt of an over-cap day."""
    if not facts.is_meal_receipt:
        return not_applicable("not a meal receipt")
    day = facts.meal_day
    if day.rule_id != rule_id:
        return not_applicable(f"{day.rule_id} governs the meal cap for {facts.entity} employees")
    if facts.split is not None and "MEAL" in facts.split.replaces:
        # TIME-03 replaces the threshold rule being split around: report the split, not the breach.
        return not_applicable("TIME-03 reports the split around the meal cap")
    if day.cap_usd is None:
        if rule_id == "REG-03":
            return undetermined("the cap is in euro and no euro rate is on record for the receipt's date")
        # Domestic or international is unknown. Both caps often give the same answer.
        lower, higher = day.cap_bounds
        spent = f"{usd(day.per_person_usd)} per person that day"
        if day.per_person_usd <= lower:
            return satisfied(f"{spent} is within both the domestic and the international cap")
        if day.per_person_usd > higher:
            return violated((), f"{spent} is above both the domestic and the international cap")
        return undetermined(
            "the employee's home currency or the receipt's currency is unknown, so it cannot be told "
            f"whether the {usd(lower)} or the {usd(higher)} cap applies"
        )
    across = (
        f"across {len(day.receipt_ids)} meal receipts that day" if len(day.receipt_ids) > 1 else "that day"
    )
    spent = f"{usd(day.per_person_usd)} per person {across}"
    if day.per_person_usd > day.cap_usd:
        return violated((), f"{spent} is above the cap of {usd(day.cap_usd)}")
    return satisfied(f"{spent} is within the cap of {usd(day.cap_usd)}")


@rule("MEAL-01")
def meal_01(receipt, facts, p) -> Decision:
    """Daily meal cap per person: one figure for domestic travel, a higher one for international."""
    return meal_cap("MEAL-01", receipt, facts)


@rule("MEAL-02")
def meal_02(receipt, facts, p) -> Decision:
    """A meal receipt whose total is above the threshold must record the number of attendees."""
    if not facts.is_meal_receipt:
        return not_applicable("not a meal receipt")
    if facts.total_usd is None:
        return undetermined("the receipt shows no total that can be compared in USD")
    if facts.total_usd <= p.meal02_total_usd:
        return satisfied(f"receipt total {usd(facts.total_usd)} is within the threshold")
    if facts.attendees is None:
        return violated((), f"receipt total {usd(facts.total_usd)} with no attendee count recorded")
    return satisfied(f"{facts.attendees} attendees recorded")
