"""The keyword baseline: the kind of system this project replaces."""

from decimal import Decimal

from validator.baseline import KEYWORDS, KeywordBaseline, keyword_disposition
from validator.models import NormalisedItem
from validator.normaliser import clean


def classify(receipts, policy, receipt_id):
    receipt = next(r for r in receipts if r.receipt_id == receipt_id)
    items = tuple(
        NormalisedItem(
            line_id=line.line_id,
            description_raw=line.description_raw,
            description_clean=clean(line.description_raw),
            description_en=clean(line.description_raw),
            language=line.language,
        )
        for line in receipt.line_items
    )
    return KeywordBaseline(policy).classify(receipt, items)


def test_keywords_cover_exactly_the_restricted_categories(policy):
    restricted = [category for category, is_restricted in policy.tables.categories.items() if is_restricted]
    assert list(KEYWORDS) == restricted  # same ten, in taxonomy order


def test_keyword_baseline_flags_rcp_004(receipts, policy):
    items = classify(receipts, policy, "RCP-004")
    assert items[0].category == "alcohol"  # "Beer battered cod & chips"
    assert items[0].restricted is True
    assert keyword_disposition(items) == "flag"


def test_keyword_baseline_misses_rcp_025(receipts, policy):
    items = classify(receipts, policy, "RCP-025")
    assert [i.category for i in items] == [
        "other",
        "other",
        "other",
    ]  # "Weisswein 0,2l" has no English keyword
    assert keyword_disposition(items) == "pass"


def test_no_hit_is_other_at_full_confidence(receipts, policy):
    items = classify(receipts, policy, "RCP-001")
    assert all((i.category, i.restricted, i.confidence) == ("other", False, Decimal("1")) for i in items)
    assert keyword_disposition(items) == "pass"


def test_matching_is_on_word_boundaries_and_ignores_case(policy):
    from validator.baseline import keyword_category

    assert keyword_category("CRAFT BEER 6-pack") == "alcohol"
    assert keyword_category("Root beers") is None  # "beers" is not the keyword "beer"
    assert keyword_category("Swine flu pamphlet") is None  # "wine" inside another word
    assert keyword_category("Amazon gift card") == "gift_card"


def test_first_matching_category_in_taxonomy_order_wins():
    from validator.baseline import keyword_category

    # "smart watch" is personal electronics, listed before jewelry ("watch").
    assert keyword_category("Smart watch band") == "personal_electronics"
    assert keyword_category("Wrist watch") == "jewelry"


def test_baseline_has_a_name_and_no_model(policy):
    baseline = KeywordBaseline(policy)
    assert (baseline.name, baseline.prompt_version, baseline.model) == ("keyword", "none", None)
