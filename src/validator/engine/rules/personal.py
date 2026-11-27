"""Personal items, health and laundry (non-reimbursable-items.md).

PERS-03 and HOUSE-01 are category bans.
"""

from validator.engine.decision import Decision, not_applicable, satisfied, undetermined, violated, waived
from validator.engine.facts import baggage_eligible
from validator.engine.registry import rule


def _baggage_covers(facts, p) -> bool:
    """One allowance per delay, shared between toiletries and clothing, across every receipt
    that records the reference. Up to the allowance everything eligible is covered; above it,
    nothing is."""
    return facts.baggage is not None and facts.baggage.total_usd <= p.baggage_allowance_usd


@rule("PERS-01")
def pers_01(receipt, facts, p) -> Decision:
    """Personal care is not reimbursable. The baggage-delay allowance covers essential
    toiletries only; a massage or a haircut is never covered."""
    personal_care = [item for item in facts.items if item.category == "personal_care"]
    if not personal_care:
        return not_applicable("no personal care item on the receipt")
    covered = _baggage_covers(facts, p)
    in_breach = [item for item in personal_care if not (covered and baggage_eligible(item))]
    if not in_breach:
        return waived(
            "essential toiletries within the baggage-delay allowance, with the delay reference recorded"
        )
    return violated(in_breach, "personal care items not covered by a baggage-delay allowance")


@rule("PERS-02")
def pers_02(receipt, facts, p) -> Decision:
    """Clothing is not reimbursable, except within the baggage-delay allowance."""
    clothing = [item for item in facts.items if item.category == "clothing"]
    if not clothing:
        return not_applicable("no clothing item on the receipt")
    if _baggage_covers(facts, p):
        return waived("clothing within the baggage-delay allowance, with the delay reference recorded")
    if facts.baggage is not None:
        return violated(clothing, f"baggage-delay spend of ${facts.baggage.total_usd} is above the allowance")
    return violated(clothing, "clothing with no baggage-delay reference recorded")


@rule("LAUNDRY-01")
def laundry_01(receipt, facts, p) -> Decision:
    """Laundry is reimbursable only on trips of the minimum length or longer."""
    laundry = [item for item in facts.items if item.category == "laundry_service"]
    if not laundry:
        return not_applicable("no laundry item on the receipt")
    if receipt.trip_id is None:
        return violated(laundry, "laundry on a receipt with no trip record")
    if receipt.trip_nights is None:
        return undetermined("the trip record has no length to compare")
    if receipt.trip_nights < p.laundry01_min_nights:
        return violated(laundry, f"laundry on a trip of {receipt.trip_nights} nights")
    return satisfied(f"laundry on a trip of {receipt.trip_nights} nights")


@rule("HEALTH-01")
def health_01(receipt, facts, p) -> Decision:
    """OTC medication is reimbursable only on a trip, up to a total across the trip's receipts.
    Prescription medication is never reimbursable.

    One decision covers both. It takes the higher severity when a prescription is present and
    cites only the lines that are themselves in breach. Prescription medication has no
    taxonomy category: it arrives as `other` with an item-kind hint.
    """
    otc = [item for item in facts.items if item.category == "health_otc"]
    prescriptions = [
        item for item in facts.items if item.category == "other" and item.kind == "prescription_medication"
    ]
    if not otc and not prescriptions:
        return not_applicable("no medication on the receipt")

    if not otc:
        otc_breach = None
    elif facts.otc_trip_total_usd is None:
        otc_breach = "OTC medication on a receipt with no trip record"
    elif facts.otc_trip_total_usd > p.health01_trip_cap_usd:
        otc_breach = f"OTC medication of ${facts.otc_trip_total_usd} across the trip is above the limit"
    else:
        otc_breach = None

    if prescriptions:
        because = "prescription medication is never reimbursable"
        cited = prescriptions + (otc if otc_breach else [])
        if otc_breach:
            because += f"; {otc_breach}"
        return violated(cited, because, severity=p.health01_prescription_severity)
    if otc_breach:
        return violated(otc, otc_breach)
    return satisfied(f"OTC medication of ${facts.otc_trip_total_usd} across the trip is within the limit")
