"""The keyword baseline: the kind of system this project replaces.

A matcher over the raw line text using a list of restricted words. The words come from the
"Typical examples" column of the category taxonomy and from the item lists in the policy
documents, in English. They were not chosen by looking at the receipts and are not tuned
against them.

A hit assigns the restricted category; no hit assigns `other`. On its own the baseline's
disposition is `flag` on any hit and `pass` otherwise.
"""

import re
from collections.abc import Sequence
from decimal import Decimal

from validator.engine.catalogue import Policy
from validator.models import ClassifiedItem, NormalisedItem, Receipt

# The ten restricted categories, in taxonomy order. The first category with a match wins.
KEYWORDS: dict[str, list[str]] = {
    "alcohol": ["beer", "wine", "spirits", "cocktail", "cocktails", "corkage", "liquor"],
    "tobacco": [
        "cigarette", "cigarettes", "cigar", "cigars", "tobacco", "vaping", "vape", "e-liquid", "e-liquids",
    ],
    "personal_electronics": [
        "headphones", "earbuds", "smart watch", "smart watches", "fitness tracker", "fitness trackers",
        "tablet", "tablets", "e-reader", "e-readers", "games console", "camera", "cameras", "drone",
        "drones", "television", "portable speaker", "item tracker", "tracker", "trackers",
        "screen protector",
    ],
    "gift": [
        "flowers", "gift basket", "gift baskets", "greeting card", "greeting cards", "branded merchandise",
    ],
    "gift_card": ["gift card", "gift cards", "prepaid card", "prepaid cards", "voucher", "vouchers"],
    "household_goods": [
        "cleaning supplies", "laundry products", "paper towels", "toilet paper", "tissues", "kitchenware",
        "drinkware", "bedding", "furniture", "small appliance", "small appliances", "home décor",
        "home decor",
    ],
    "personal_care": [
        "toiletries", "cosmetics", "razor", "razors", "haircut", "haircuts", "salon", "spa", "massage",
    ],
    "clothing": ["clothing", "apparel", "footwear", "belt", "belts", "tie", "ties", "bag", "bags"],
    "gambling": ["gambling", "casino", "casino chips", "betting", "lottery"],
    "jewelry": ["jewelry", "watch", "watches", "bracelet", "bracelets"],
}  # fmt: skip

_PATTERNS = {
    category: re.compile(r"\b(?:" + "|".join(re.escape(word) for word in words) + r")\b", re.IGNORECASE)
    for category, words in KEYWORDS.items()
}


def keyword_category(text: str) -> str | None:
    """The first restricted category with a keyword in ``text``, on word boundaries, ignoring case."""
    for category, pattern in _PATTERNS.items():
        if pattern.search(text):
            return category
    return None


class KeywordBaseline:
    """A Classifier that needs no model."""

    name = "keyword"
    prompt_version = "none"
    model = None

    def __init__(self, policy: Policy):
        self.policy = policy

    def classify(
        self, receipt: Receipt, items: Sequence[NormalisedItem], *, repetition: int = 0
    ) -> tuple[ClassifiedItem, ...]:
        classified = []
        for item in items:
            hit = keyword_category(item.description_raw)
            classified.append(
                ClassifiedItem(
                    line_id=item.line_id,
                    category=hit or "other",
                    restricted=hit is not None,
                    confidence=Decimal("1"),  # a keyword matcher has no notion of doubt
                    description_en=item.description_en,
                    rationale=f"keyword match: {hit}" if hit else "no restricted keyword in the text",
                )
            )
        return tuple(classified)


def keyword_disposition(items: Sequence[ClassifiedItem]) -> str:
    """Flag on any restricted hit, pass otherwise: no rules, no context."""
    return "flag" if any(item.restricted for item in items) else "pass"
