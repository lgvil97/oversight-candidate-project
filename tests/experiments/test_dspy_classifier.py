"""Variant B: the DSPy classifier. Every model call it makes goes through the governed client."""

import json
import re
from decimal import Decimal

import pytest

pytest.importorskip("dspy", reason="the experiments extra is not installed")

from llm_fakes import FakeTransport, ledger_lines, write_config  # noqa: E402

from experiments.dspy_classifier import DspyClassifier  # noqa: E402
from validator.llm import BudgetExceeded, LLMClient  # noqa: E402
from validator.models import NormalisedItem  # noqa: E402
from validator.normaliser import clean  # noqa: E402


class DspyAnswering(FakeTransport):
    """Answers a DSPy request with a category for every line ID found in it."""

    def __init__(self, categories, extra=None, **kwargs):
        super().__init__(**kwargs)
        self.categories, self.extra = categories, extra or {}

    def __call__(self, payload):
        self.calls.append(payload)
        line_ids = dict.fromkeys(re.findall(r"RCP-\d{3}-L\d+", payload["messages"][-1]["content"]))
        lines = [
            {
                "line_id": line_id,
                "category": self.categories[line_id],
                "confidence": 0.9,
                "recipient": None,
                "kind": "none",
                "rationale": "stand-in",
                **self.extra.get(line_id, {}),
            }
            for line_id in line_ids
        ]
        return self.reply(json.dumps({"classified_lines": lines}))


def by_id(receipts, receipt_id):
    return next(r for r in receipts if r.receipt_id == receipt_id)


def plain_items(receipt):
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


@pytest.fixture
def gold_categories(gold):
    return {line_id: category for answer in gold.values() for line_id, category in answer.categories.items()}


def classifier(tmp_path, policy, transport, **config):
    return DspyClassifier(LLMClient(write_config(tmp_path, **config), transport=transport), policy)


def test_dspy_makes_its_one_call_through_the_governed_client(receipts, policy, tmp_path, gold_categories):
    transport = DspyAnswering(gold_categories)
    receipt = by_id(receipts, "RCP-010")
    items = classifier(tmp_path, policy, transport).classify(receipt, plain_items(receipt))
    assert [(i.line_id, i.category, i.restricted) for i in items] == [
        ("RCP-010-L1", "food_beverage", False),
        ("RCP-010-L2", "alcohol", True),
        ("RCP-010-L3", "service_fee", False),
    ]
    assert items[1].confidence == Decimal("0.9")
    assert len(transport.calls) == 1
    (line,) = ledger_lines(tmp_path)
    assert line["purpose"] == "experiment:B"
    # The governed request: the allowlisted model, a schema, a token limit, data collection denied.
    payload = transport.calls[0]
    assert payload["model"] == "anthropic/claude-haiku-5.5"
    assert payload["max_tokens"] == 300 + 200 * 3
    assert payload["provider"]["data_collection"] == "deny"
    assert "classified_lines" in payload["response_format"]["json_schema"]["schema"]["properties"]
    assert "temperature" not in payload


def test_second_identical_call_comes_from_the_governed_cache(receipts, policy, tmp_path, gold_categories):
    transport = DspyAnswering(gold_categories)
    dspy_classifier = classifier(tmp_path, policy, transport)
    receipt = by_id(receipts, "RCP-010")
    first = dspy_classifier.classify(receipt, plain_items(receipt))
    second = dspy_classifier.classify(receipt, plain_items(receipt))
    assert first == second and len(transport.calls) == 1
    dspy_classifier.classify(receipt, plain_items(receipt), repetition=1)
    assert len(transport.calls) == 2


def test_same_guards_apply(receipts, policy, tmp_path, gold_categories):
    extra = {
        "RCP-022-L1": {
            "recipient": {"name": "R. Delgado", "type": "government_official", "quote": "guest R. Delgado"}
        },
        "RCP-022-L2": {
            "recipient": {"name": "The Mayor", "type": "government_official", "quote": "for the mayor"}
        },
    }
    transport = DspyAnswering(gold_categories, extra)
    receipt = by_id(receipts, "RCP-022")
    first, second = classifier(tmp_path, policy, transport).classify(receipt, plain_items(receipt))
    assert first.recipient is not None and first.recipient.name == "R. Delgado"
    assert second.recipient is None  # the quote is not in the line text
    assert second.restricted is True  # `gift`, from the taxonomy table


def test_missing_line_becomes_other_with_zero_confidence(receipts, policy, tmp_path, gold_categories):
    class LeavesOneOut(DspyAnswering):
        def __call__(self, payload):
            raw = super().__call__(payload)
            body = json.loads(raw["choices"][0]["message"]["content"])
            body["classified_lines"] = body["classified_lines"][:1]
            return self.reply(json.dumps(body))

    receipt = by_id(receipts, "RCP-010")
    items = classifier(tmp_path, policy, LeavesOneOut(gold_categories)).classify(
        receipt, plain_items(receipt)
    )
    assert [(i.category, i.confidence) for i in items[1:]] == [("other", Decimal("0"))] * 2


def test_unusable_answer_is_asked_for_once_more_then_degrades(receipts, policy, tmp_path):
    transport = FakeTransport(content='{"something_else": 1}')
    receipt = by_id(receipts, "RCP-010")
    items = classifier(tmp_path, policy, transport).classify(receipt, plain_items(receipt))
    assert len(transport.calls) == 2
    assert all((i.category, i.confidence) == ("other", Decimal("0")) for i in items)


def test_budget_refusal_surfaces_as_budget_exceeded(receipts, policy, tmp_path, gold_categories):
    transport = DspyAnswering(gold_categories)
    receipt = by_id(receipts, "RCP-010")
    with pytest.raises(BudgetExceeded):
        classifier(tmp_path, policy, transport, run_cap_usd="0").classify(receipt, plain_items(receipt))
    assert not transport.calls


def test_the_view_passed_to_dspy_has_no_forbidden_field(receipts, policy, tmp_path, gold_categories, gold):
    transport = DspyAnswering(gold_categories)
    dspy_classifier = classifier(tmp_path, policy, transport)
    for receipt_id in ("RCP-002", "RCP-016", "RCP-022"):
        receipt = by_id(receipts, receipt_id)
        dspy_classifier.classify(receipt, plain_items(receipt))
        sent = json.dumps(transport.calls[-1]["messages"], ensure_ascii=False)
        for secret in (
            receipt.employee_id,
            receipt.submitted_expense_type,
            receipt.trip_id,
            receipt.pre_approval_ref,
        ):
            assert secret is None or secret not in sent, (receipt_id, secret)
        assert "attendee" not in sent and "labels" not in sent
        assert gold[receipt_id].notes not in sent
        assert receipt.merchant_name in sent and receipt.line_items[0].description_raw in sent


def test_prompt_carries_the_same_taxonomy_text(receipts, policy, tmp_path, gold_categories):
    from validator.classifier import taxonomy_text

    transport = DspyAnswering(gold_categories)
    receipt = by_id(receipts, "RCP-010")
    classifier(tmp_path, policy, transport).classify(receipt, plain_items(receipt))
    system = transport.calls[0]["messages"][0]
    assert system["role"] == "system"
    # DSPy indents the instructions, so compare line by line.
    sent_lines = {line.strip() for line in system["content"].splitlines()}
    assert all(line.strip() in sent_lines for line in taxonomy_text().splitlines())


def test_non_itemized_receipt_makes_no_model_call(receipts, policy, tmp_path, gold_categories):
    transport = DspyAnswering(gold_categories)
    receipt = by_id(receipts, "RCP-023")
    (item,) = classifier(tmp_path, policy, transport).classify(receipt, plain_items(receipt))
    assert (item.category, item.confidence) == ("other", Decimal("1"))
    assert not transport.calls


def test_it_is_a_classifier_with_a_name_and_a_version(policy, tmp_path):
    dspy_classifier = classifier(tmp_path, policy, FakeTransport())
    assert dspy_classifier.name == "dspy_zero_shot"
    assert dspy_classifier.prompt_version == "dspy-v1"
    assert dspy_classifier.model == "anthropic/claude-haiku-5.5"
