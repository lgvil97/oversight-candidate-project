"""Stage 5: decisions become the output row, in the brief's shape, with evidence."""

import json
from decimal import Decimal

import pytest
from factories import make_case

from validator.engine.engine import evaluate
from validator.policy_docs import plain
from validator.reporter import build_output
from validator.retriever import retrieve

META = {"model": "anthropic/claude-haiku-5.5", "prompt_version": "v1"}

ROW_FIELDS = {"receipt_id", "disposition", "line_items", "exceptions", "review_signals"}
ADDED_ROW_FIELDS = {"trace", "retrieved_rules", "model", "prompt_version", "policy_version"}
LINE_FIELDS = {"line_id", "description_raw", "category", "restricted", "confidence"}
ADDED_LINE_FIELDS = {"description_en", "recipient", "kind", "rationale"}
EXCEPTION_FIELDS = {"rule_id", "policy_doc", "severity", "line_ids", "evidence", "explanation"}
SIGNAL_FIELDS = {"rule_id", "reason"}


@pytest.fixture(scope="module")
def gold_outputs(gold_cases, gold_results, policy):
    return {
        case.receipt.receipt_id: build_output(
            case,
            gold_results[case.receipt.receipt_id],
            retrieve(case.receipt, case.items, policy),
            policy,
            META,
        )
        for case in gold_cases
    }


def test_output_has_the_brief_fields(gold_outputs):
    row = gold_outputs["RCP-014"]
    assert set(row) == ROW_FIELDS | ADDED_ROW_FIELDS
    assert all(set(line) == LINE_FIELDS | ADDED_LINE_FIELDS for line in row["line_items"])
    assert all(set(exception) == EXCEPTION_FIELDS for exception in row["exceptions"])
    assert all(set(signal) == SIGNAL_FIELDS for signal in row["review_signals"])
    assert (row["receipt_id"], row["disposition"]) == ("RCP-014", "flag")


def test_rcp_014_matches_the_brief_example(gold_outputs):
    row = gold_outputs["RCP-014"]
    first = row["line_items"][0]
    assert (first["line_id"], first["description_raw"]) == ("RCP-014-L1", "Tide Pods laundry detergent 42ct")
    assert (first["category"], first["restricted"], first["confidence"]) == ("household_goods", True, 1.0)
    alc03 = next(e for e in row["exceptions"] if e["rule_id"] == "ALC-03")
    assert alc03["policy_doc"] == "meals-and-entertainment-policy.md"
    assert (alc03["severity"], alc03["line_ids"]) == ("high", ["RCP-014-L4"])
    assert alc03["evidence"].startswith("Alcohol purchased from a package store, liquor store")
    assert "5411" in alc03["explanation"]
    assert [s["rule_id"] for s in row["review_signals"]] == ["MCC-02"]
    assert [e["rule_id"] for e in row["exceptions"]] == ["ALC-03", "DOC-03", "HOUSE-01"]


def test_exception_evidence_is_verbatim_policy_text(gold_outputs, policy):
    seen = 0
    for row in gold_outputs.values():
        for exception in row["exceptions"]:
            spec = policy.rules[exception["rule_id"]]
            assert exception["evidence"] == spec.quote
            assert plain(exception["evidence"]) in spec.text
            assert exception["policy_doc"] == spec.doc
            assert exception["explanation"]
            seen += 1
    assert seen == 28  # every expected exception in the dataset


def test_rows_are_plain_json_with_no_answer_fields(gold_outputs):
    for row in gold_outputs.values():
        text = json.dumps(row)
        assert json.loads(text) == row
        assert '"labels"' not in text and '"notes"' not in text
        assert all(isinstance(line["confidence"], float) for line in row["line_items"])


def test_trace_holds_every_decision(gold_outputs, gold_results):
    row = gold_outputs["RCP-016"]
    assert [t["rule_id"] for t in row["trace"]] == [d.rule_id for d in gold_results["RCP-016"].decisions]
    assert all(set(t) == {"rule_id", "outcome", "severity", "line_ids", "because"} for t in row["trace"])
    alc01 = next(t for t in row["trace"] if t["rule_id"] == "ALC-01")
    assert alc01["outcome"] == "NOT_APPLICABLE" and "REG-01" in alc01["because"]


def test_retrieved_rules_say_why(gold_outputs):
    retrieved = {r["rule_id"]: r["why"] for r in gold_outputs["RCP-014"]["retrieved_rules"]}
    assert "RCP-014-L4" in retrieved["ALC-03"]
    assert "EXC-01" not in retrieved


def test_meta_and_policy_version_are_stamped(gold_outputs, policy):
    row = gold_outputs["RCP-001"]
    assert (row["model"], row["prompt_version"]) == ("anthropic/claude-haiku-5.5", "v1")
    assert row["policy_version"] == policy.version


def test_recipient_is_reported_on_the_line(gold_outputs):
    line = gold_outputs["RCP-022"]["line_items"][1]
    assert line["recipient"] == {
        "name": "R. Delgado",
        "type": "government_official",
        "quote": "for R. Delgado, City Procurement Office",
    }
    assert gold_outputs["RCP-001"]["line_items"][0]["recipient"] is None


def test_undetermined_becomes_review_signal(policy):
    # A GBP receipt for an EMEA employee: REG-04 needs a euro rate the receipt does not carry.
    case = make_case(
        [{"cat": "office_supplies", "usd": "60.00"}],
        employee_country="GB",
        submitted_expense_type="Office Supplies",
        currency="GBP",
        fx_rate_to_usd="1.25",
    )
    result = evaluate(case, (), policy)
    row = build_output(case, result, retrieve(case.receipt, case.items, policy), policy, META)
    assert row["disposition"] == "review"
    assert row["exceptions"] == []
    (signal,) = row["review_signals"]
    assert signal["rule_id"] == "REG-04" and "euro" in signal["reason"]
    assert next(t for t in row["trace"] if t["rule_id"] == "REG-04")["outcome"] == "UNDETERMINED"


def test_confidence_is_reported_as_given(policy):
    case = make_case(
        [{"cat": "office_supplies", "usd": "6.00", "conf": "0.62"}], submitted_expense_type="Office Supplies"
    )
    row = build_output(case, evaluate(case, (), policy), (), policy, META)
    assert row["line_items"][0]["confidence"] == float(Decimal("0.62"))
