"""Gift rules (gifts-and-awards-policy.md). GIFT-02 is a category ban.

Which lines are gifts, and which rule tests each one, is decided once in the facts
(``facts._gifts``): a line given to a government official is tested by GIFT-04 only, a gift
card by GIFT-02 only, a gift to an employee by GIFT-03, and everything else by GIFT-01.
"""

from validator.engine.decision import Decision, not_applicable, satisfied, usd, violated
from validator.engine.registry import rule


@rule("GIFT-01")
def gift_01(receipt, facts, p) -> Decision:
    """Client gifts are capped per recipient per occasion, and a gift of the minimum value or
    more must name its recipient.

    An occasion is one receipt: lines naming the same recipient are added together. Unnamed
    gifts are each tested on their own. When both parts apply, one exception cites every line.
    """
    gifts = facts.gifts
    if not gifts.by_recipient and not gifts.unnamed:
        return not_applicable("no client gift on the receipt")
    over_cap = {
        name: lines
        for name, lines in gifts.by_recipient.items()
        if sum(line.amount_usd for line in lines) > p.gift01_cap_usd
    }
    unnamed = [line for line in gifts.unnamed if line.amount_usd >= p.gift01_named_min_usd]
    if not over_cap and not unnamed:
        if facts.split is not None and "GIFT-01" in facts.split.replaces:
            return not_applicable("TIME-03 reports the split around the gift cap")
        return satisfied(
            "every recipient's gifts are within the cap, and no unnamed gift reaches the minimum"
        )
    reasons = []
    for lines in over_cap.values():
        total = sum(line.amount_usd for line in lines)
        reasons.append(f"gifts of {usd(total)} to {lines[0].recipient.name} are above the cap")
    if unnamed:
        reasons.append(f"{len(unnamed)} gift(s) of {usd(p.gift01_named_min_usd)} or more name no recipient")
    cited = [line for lines in over_cap.values() for line in lines] + unnamed
    return violated(cited, "; ".join(reasons))


@rule("GIFT-03")
def gift_03(receipt, facts, p) -> Decision:
    """Recognition gifts for employees go through HR and are not reimbursable on an expense report."""
    if not facts.gifts.employee:
        return not_applicable("no gift to an employee on the receipt")
    return violated(facts.gifts.employee, "gift to an employee on an expense report")


@rule("GIFT-04")
def gift_04(receipt, facts, p) -> Decision:
    """Anything of value provided to a government official is prohibited, at any amount.

    Cites every line provided to the official, including a meal line that also covers the
    employee's own meal, but never a gratuity. Replaces GIFT-01 for those lines.
    """
    if not facts.official_lines:
        return not_applicable("nothing on the receipt is provided to a government official")
    names = sorted({line.recipient.name for line in facts.official_lines})
    return violated(facts.official_lines, f"provided to a government official: {', '.join(names)}")
