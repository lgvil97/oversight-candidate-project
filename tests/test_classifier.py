"""Stage 2: what the classifier is shown, and the code guards applied to what it answers."""

import json
from decimal import Decimal

import pytest
from llm_fakes import ledger_lines

from validator.classifier import DirectClassifier, classifier_view, finalise, render_messages
from validator.llm import BudgetExceeded
from validator.models import NormalisedItem
from validator.normaliser import clean, render_translation_messages

FORBIDDEN = ("submitted_expense_type", "attendee", "pre_approval", "employee", "labels", "notes", "trip")


def by_id(receipts, receipt_id):
    return next(r for r in receipts if r.receipt_id == receipt_id)


def plain_items(receipt):
    """Normalised items with no translation: English text equals the cleaned text."""
    return tuple(
        NormalisedItem(
            line_id=line.line_id,
            description_raw=line.description_raw,
            description_clean=clean(line.description_raw),
            description_en=clean(line.description_raw),
            language=line.language,
        )
        for line in receipt.line_items
    )


def answer(*lines):
    full = []
    for line in lines:
        full.append({"confidence": 0.95, "recipient": None, "kind": "none", "rationale": "because", **line})
    return json.dumps({"lines": full})


def test_classifier_view_has_no_forbidden_fields(receipts):
    for receipt in receipts:
        view = classifier_view(receipt, plain_items(receipt))
        assert set(view) == {"merchant_name", "mcc", "mcc_description", "currency", "lines"}
        assert all(
            set(line) == {"line_id", "text_raw", "text_en", "quantity", "unit_price"}
            for line in view["lines"]
        )
        text = json.dumps(view, default=str)
        for word in FORBIDDEN:
            assert word not in text, (receipt.receipt_id, word)


def test_prompts_contain_no_gold_text(receipts, gold):
    for receipt in receipts:
        items = plain_items(receipt)
        prompts = json.dumps(render_messages(classifier_view(receipt, items)), ensure_ascii=False)
        prompts += json.dumps(render_translation_messages(items), ensure_ascii=False)
        answer_text = [gold[receipt.receipt_id].notes] + [
            e.reason for e in gold[receipt.receipt_id].exceptions
        ]
        for text in answer_text:
            assert text not in prompts, receipt.receipt_id


def test_prompt_holds_the_taxonomy_and_asks_for_only_its_categories():
    system = render_messages({"lines": []})[0]["content"]
    assert "| `alcohol` | yes |" in system and "| `other` | no |" in system
    assert "Names lie." in system
    assert "Use only the 21 categories" in system
    assert "{taxonomy}" not in system
    assert "$" not in system.split("| Category |")[0]  # no policy threshold in the instructions


def test_classify_returns_items_in_receipt_order(receipts, policy, fake_llm, fake_transport):
    receipt = by_id(receipts, "RCP-010")
    fake_transport.content = answer(
        {"line_id": "RCP-010-L3", "category": "service_fee"},
        {"line_id": "RCP-010-L1", "category": "food_beverage"},
        {"line_id": "RCP-010-L2", "category": "alcohol", "confidence": 0.9},
    )
    items = DirectClassifier(fake_llm, policy).classify(receipt, plain_items(receipt))
    assert [(i.line_id, i.category, i.restricted) for i in items] == [
        ("RCP-010-L1", "food_beverage", False),
        ("RCP-010-L2", "alcohol", True),
        ("RCP-010-L3", "service_fee", False),
    ]
    assert items[1].confidence == Decimal("0.9")
    assert items[1].description_en == "Draft IPA 16oz"
    (call,) = fake_transport.calls
    assert call["response_format"]["json_schema"]["schema"]["properties"]["lines"]["type"] == "array"
    assert "Draft IPA 16oz" in call["messages"][-1]["content"]
    assert ledger_lines(fake_llm.ledger_path.parent.parent)[0]["purpose"] == "classifier"


def test_restricted_comes_from_table_not_model(receipts, policy):
    receipt = by_id(receipts, "RCP-010")
    raw = [
        {"line_id": "RCP-010-L1", "category": "food_beverage", "restricted": True, "confidence": 1},
        {"line_id": "RCP-010-L2", "category": "alcohol", "restricted": False, "confidence": 1},
        {"line_id": "RCP-010-L3", "category": "service_fee", "confidence": 1},
    ]
    items = finalise(receipt, plain_items(receipt), raw, policy)
    assert [i.restricted for i in items] == [False, True, False]


def test_recipient_with_invented_quote_is_dropped(receipts, policy):
    receipt = by_id(receipts, "RCP-022")
    official = {"name": "R. Delgado", "type": "government_official"}
    raw = [
        {"line_id": "RCP-022-L1", "category": "food_beverage", "confidence": 1,
         "recipient": {**official, "quote": "guest R. Delgado, City Procurement Office"}},
        {"line_id": "RCP-022-L2", "category": "gift", "confidence": 1,
         "recipient": {**official, "quote": "for the mayor's office"}},
    ]  # fmt: skip
    first, second = finalise(receipt, plain_items(receipt), raw, policy)
    assert first.recipient is not None and first.recipient.type == "government_official"
    assert second.recipient is None


@pytest.mark.parametrize(
    "recipient",
    [
        {"name": "", "type": "client", "quote": "Gift basket"},
        {"name": "R. Delgado", "type": "mayor", "quote": "Gift basket"},
        {"name": "R. Delgado", "type": "client", "quote": ""},
        {"name": "R. Delgado"},
        "R. Delgado",
    ],
)
def test_malformed_recipient_is_dropped(receipts, policy, recipient):
    receipt = by_id(receipts, "RCP-022")
    raw = [
        {"line_id": "RCP-022-L1", "category": "food_beverage", "confidence": 1},
        {"line_id": "RCP-022-L2", "category": "gift", "confidence": 1, "recipient": recipient},
    ]
    assert finalise(receipt, plain_items(receipt), raw, policy)[1].recipient is None


def test_recipient_quote_may_come_from_the_english_text(receipts, policy):
    receipt = by_id(receipts, "RCP-031")
    (item,) = plain_items(receipt)
    item = item.model_copy(update={"description_en": "Dry cleaning - 2 shirts for A. Moreau"})
    raw = [{"line_id": "RCP-031-L1", "category": "laundry_service", "confidence": 1,
            "recipient": {"name": "A. Moreau", "type": "unclear", "quote": "for A. Moreau"}}]  # fmt: skip
    assert finalise(receipt, (item,), raw, policy)[0].recipient.name == "A. Moreau"


def test_missing_line_becomes_other_with_zero_confidence(receipts, policy):
    receipt = by_id(receipts, "RCP-010")
    raw = [{"line_id": "RCP-010-L1", "category": "food_beverage", "confidence": 1}]
    items = finalise(receipt, plain_items(receipt), raw, policy)
    assert [(i.category, i.confidence) for i in items[1:]] == [
        ("other", Decimal("0")),
        ("other", Decimal("0")),
    ]
    assert items[0].category == "food_beverage"


def test_unknown_category_becomes_other_with_zero_confidence(receipts, policy):
    receipt = by_id(receipts, "RCP-032")
    raw = [{"line_id": "RCP-032-L1", "category": "saas", "confidence": 0.99}]
    (item,) = finalise(receipt, plain_items(receipt), raw, policy)
    assert (item.category, item.confidence, item.restricted) == ("other", Decimal("0"), False)
    assert "saas" in item.rationale


def test_unknown_line_id_is_dropped(receipts, policy):
    receipt = by_id(receipts, "RCP-032")
    raw = [
        {"line_id": "RCP-032-L1", "category": "software_subscription", "confidence": 1},
        {"line_id": "RCP-032-L7", "category": "alcohol", "confidence": 1},
    ]
    items = finalise(receipt, plain_items(receipt), raw, policy)
    assert [i.line_id for i in items] == ["RCP-032-L1"]


@pytest.mark.parametrize("given, kept", [(1.7, "1"), (-0.2, "0"), ("high", "0"), (None, "0"), (0.62, "0.62")])
def test_confidence_is_kept_between_zero_and_one(receipts, policy, given, kept):
    receipt = by_id(receipts, "RCP-032")
    raw = [{"line_id": "RCP-032-L1", "category": "software_subscription", "confidence": given}]
    assert finalise(receipt, plain_items(receipt), raw, policy)[0].confidence == Decimal(kept)


def test_unknown_kind_becomes_none(receipts, policy):
    receipt = by_id(receipts, "RCP-032")
    raw = [{"line_id": "RCP-032-L1", "category": "other", "confidence": 1, "kind": "spaceship"}]
    assert finalise(receipt, plain_items(receipt), raw, policy)[0].kind == "none"
    raw[0]["kind"] = "mobile_handset"
    assert finalise(receipt, plain_items(receipt), raw, policy)[0].kind == "mobile_handset"


def test_non_itemized_receipt_makes_no_model_call(receipts, policy, fake_llm, fake_transport):
    receipt = by_id(receipts, "RCP-023")
    (item,) = DirectClassifier(fake_llm, policy).classify(receipt, plain_items(receipt))
    assert not fake_transport.calls
    assert (item.category, item.confidence, item.restricted) == ("other", Decimal("1"), False)


def test_invalid_response_retried_once_then_degrades(receipts, policy, fake_llm, fake_transport):
    receipt = by_id(receipts, "RCP-010")
    fake_transport.content = '{"lines": [{"line_id": "RCP-010-L1"}]}'  # valid JSON, wrong shape
    items = DirectClassifier(fake_llm, policy).classify(receipt, plain_items(receipt))
    assert len(fake_transport.calls) == 2
    assert [(i.category, i.confidence) for i in items] == [("other", Decimal("0"))] * 3


def test_invalid_response_then_a_good_one_is_used(receipts, policy, fake_llm, fake_transport):
    receipt = by_id(receipts, "RCP-032")
    fake_transport.replies.append(fake_transport.reply("not json"))
    fake_transport.content = answer({"line_id": "RCP-032-L1", "category": "software_subscription"})
    (item,) = DirectClassifier(fake_llm, policy).classify(receipt, plain_items(receipt))
    assert item.category == "software_subscription"
    assert len(fake_transport.calls) == 2


def test_a_refused_call_is_not_swallowed(receipts, policy, tmp_path, fake_transport):
    from llm_fakes import write_config

    from validator.llm import LLMClient

    llm = LLMClient(write_config(tmp_path, run_cap_usd="0"), transport=fake_transport)
    receipt = by_id(receipts, "RCP-010")
    with pytest.raises(BudgetExceeded):
        DirectClassifier(llm, policy).classify(receipt, plain_items(receipt))


def test_repetition_is_a_separate_call(receipts, policy, fake_llm, fake_transport):
    receipt = by_id(receipts, "RCP-032")
    fake_transport.content = answer({"line_id": "RCP-032-L1", "category": "software_subscription"})
    classifier = DirectClassifier(fake_llm, policy)
    classifier.classify(receipt, plain_items(receipt))
    classifier.classify(receipt, plain_items(receipt))
    classifier.classify(receipt, plain_items(receipt), repetition=1)
    assert len(fake_transport.calls) == 2


def test_recipient_whose_name_is_not_in_its_quote_is_dropped(receipts, policy):
    # A real word from the line as the quote must not carry an invented person into the engine.
    receipt = by_id(receipts, "RCP-001")
    invented = {"name": "Deputy Minister Lee", "type": "government_official", "quote": "salmon"}
    raw = [
        {"line_id": line.line_id, "category": "food_beverage", "confidence": 1} for line in receipt.line_items
    ]
    raw[0]["recipient"] = invented
    assert finalise(receipt, plain_items(receipt), raw, policy)[0].recipient is None


def test_recipient_name_is_matched_in_the_quote_ignoring_case(receipts, policy):
    receipt = by_id(receipts, "RCP-022")
    raw = [
        {"line_id": "RCP-022-L1", "category": "food_beverage", "confidence": 1},
        {
            "line_id": "RCP-022-L2",
            "category": "gift",
            "confidence": 1,
            "recipient": {
                "name": "r. delgado",
                "type": "government_official",
                "quote": "for R. Delgado, City",
            },
        },
    ]
    assert finalise(receipt, plain_items(receipt), raw, policy)[1].recipient is not None
