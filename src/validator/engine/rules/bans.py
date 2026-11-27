"""Rules of one shape: every line item in a category breaks the rule.

TECH-01, PERS-03, HOUSE-01, GIFT-02 and ENT-02 are rows of ``tables.category_bans`` in
config/policy.yaml; each row becomes one rule function here.
"""

from validator.engine.decision import Decision, not_applicable, violated
from validator.engine.registry import RuleFn


def make_category_ban(rule_id: str, category: str) -> RuleFn:
    def category_ban(receipt, facts, p) -> Decision:
        banned = [item for item in facts.items if item.category == category]
        if not banned:
            return not_applicable(f"no {category} item on the receipt")
        return violated(banned, f"{category} items are never reimbursable")

    category_ban.__name__ = f"category_ban_{rule_id.lower().replace('-', '_')}"
    return category_ban
