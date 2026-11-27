"""Technology rules (technology-and-equipment-policy.md). TECH-01 is a category ban."""

from validator.engine.decision import Decision, not_applicable, satisfied, violated, waived
from validator.engine.registry import rule


@rule("TECH-02")
def tech_02(receipt, facts, p) -> Decision:
    """An accessory above the per-item cap, judged on its unit price in USD, needs a pre-approval."""
    accessories = [item for item in facts.items if item.category == "computer_accessory"]
    if not accessories:
        return not_applicable("no computer accessory on the receipt")
    over = [item for item in accessories if item.unit_price_usd > p.tech02_item_cap_usd]
    if not over:
        return satisfied("no accessory above the per-item cap")
    if facts.approval_kind == "pre_approval":
        return waived("an accessory is above the per-item cap and a pre-approval is recorded")
    return violated(over, "unit price above the per-item cap with no pre-approval recorded")


@rule("TECH-03")
def tech_03(receipt, facts, p) -> Decision:
    """Mobile phone hardware is never reimbursable.

    The taxonomy has no category for a handset, so it arrives as `other` with an item-kind
    hint from the classifier. The hint counts only when the category is `other`.
    """
    handsets = [item for item in facts.items if item.category == "other" and item.kind == "mobile_handset"]
    if not handsets:
        return not_applicable("no mobile handset on the receipt")
    return violated(handsets, "mobile phone hardware is procured centrally and never reimbursable")


@rule("TECH-04")
def tech_04(receipt, facts, p) -> Decision:
    """A software subscription needs a manager approval reference."""
    subscriptions = [item for item in facts.items if item.category == "software_subscription"]
    if not subscriptions:
        return not_applicable("no software subscription on the receipt")
    if facts.approval_kind == "manager_approval":
        return waived("a manager approval is recorded")
    return violated(subscriptions, "software subscription with no manager approval recorded")
