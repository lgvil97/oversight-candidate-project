"""Entertainment rules (meals-and-entertainment-policy.md). ENT-02 is a category ban."""

from validator.engine.decision import Decision, not_applicable, violated, waived
from validator.engine.registry import rule


@rule("ENT-01")
def ent_01(receipt, facts, p) -> Decision:
    """Venue spend (golf, sporting events, theatre, concerts) needs a prior VP approval.

    The taxonomy has no category for venue spend, so it arrives as `other` with an item-kind
    hint from the classifier. The hint counts only when the category is `other`.
    """
    venue = [item for item in facts.items if item.category == "other" and item.kind == "entertainment_venue"]
    if not venue:
        return not_applicable("no entertainment venue spend on the receipt")
    if facts.approval_kind == "vp_approval":
        return waived("a VP approval is recorded")
    return violated(venue, "entertainment venue spend with no VP approval recorded")
