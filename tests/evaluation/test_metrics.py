"""The measures, each checked on a case small enough to work out by hand."""

from decimal import Decimal

import pytest

from evaluation.gold import IN_SCOPE_EXCLUDED, Gold, GoldException
from evaluation.metrics import (
    calibration,
    confusion,
    evaluate_outputs,
    evidence_exactness,
    false_positives,
    macro_f1,
    missed_violations,
    per_rule,
    restricted_f1,
    retrieval_recall,
)


def gold_receipt(receipt_id, disposition, exceptions=(), signals=(), categories=None):
    categories = categories or {f"{receipt_id}-L1": "food_beverage"}
    return Gold(
        receipt_id=receipt_id,
        categories=categories,
        restricted={line_id: category == "alcohol" for line_id, category in categories.items()},
        exceptions=tuple(
            GoldException(
                rule_id=rule, policy_doc="doc.md", severity="high", line_ids=tuple(lines), reason="r"
            )
            for rule, lines in exceptions
        ),
        signals=tuple(signals),
        disposition=disposition,
        notes="",
    )


def output_row(receipt_id, disposition, exceptions=(), signals=(), lines=None, retrieved=()):
    lines = lines or [(f"{receipt_id}-L1", "food_beverage", 0.95)]
    return {
        "receipt_id": receipt_id,
        "disposition": disposition,
        "line_items": [
            {
                "line_id": line_id,
                "category": category,
                "restricted": category == "alcohol",
                "confidence": confidence,
            }
            for line_id, category, confidence in lines
        ],
        "exceptions": [{"rule_id": rule, "line_ids": list(line_ids)} for rule, line_ids in exceptions],
        "review_signals": [{"rule_id": rule, "reason": "r"} for rule in signals],
        "retrieved_rules": [{"rule_id": rule, "why": "w"} for rule in retrieved],
    }


def test_macro_f1_counts_never_predicted_category_as_zero():
    # a: precision 2/3, recall 1, F1 0.8. b: never predicted, F1 0.
    assert macro_f1(["a", "a", "b"], ["a", "a", "a"]) == pytest.approx((0.8 + 0.0) / 2)


def test_macro_f1_ignores_categories_absent_from_gold():
    assert macro_f1(["a"], ["a"]) == 1.0
    # a: precision 1, recall 1/2, F1 2/3. c is not in the answers, so it has no score of its own.
    assert macro_f1(["a", "a"], ["a", "c"]) == pytest.approx(2 / 3)


def test_restricted_f1():
    # One true positive, one missed positive, no false positive: precision 1, recall 1/2.
    assert restricted_f1([True, True, False], [True, False, False]) == pytest.approx(2 / 3)
    assert restricted_f1([False, False], [False, False]) == 1.0  # nothing to find and nothing claimed
    assert restricted_f1([True], [False]) == 0.0


def test_confusion_shape_and_totals():
    table = confusion(["flag", "flag", "review", "pass", "pass"], ["flag", "pass", "review", "pass", "flag"])
    assert list(table) == ["flag", "review", "pass"]
    assert all(list(row) == ["flag", "review", "pass"] for row in table.values())
    assert table["flag"] == {"flag": 1, "review": 0, "pass": 1}
    assert table["pass"] == {"flag": 1, "review": 0, "pass": 1}
    assert sum(sum(row.values()) for row in table.values()) == 5


def test_false_positives_and_missed():
    gold = {"A": "pass", "B": "pass", "C": "flag", "D": "flag", "E": "review"}
    pred = {"A": "review", "B": "pass", "C": "pass", "D": "review", "E": "flag"}
    assert false_positives(gold, pred) == 1  # A: a clean receipt sent for review
    assert missed_violations(gold, pred) == 2  # C and D: flagged in the answers, not flagged by the system


def test_per_rule():
    gold = {
        "A": gold_receipt("A", "flag", exceptions=[("ALC-01", ["A-L1"])], signals=["MCC-02"]),
        "B": gold_receipt("B", "flag", exceptions=[("ALC-01", ["B-L1"]), ("TECH-01", ["B-L1"])]),
    }
    outputs = [
        output_row(
            "A", "flag", exceptions=[("ALC-01", ["A-L1"]), ("DOC-03", [])], signals=["MCC-02", "EXC-03"]
        ),
        output_row("B", "pass"),
    ]
    rules = per_rule(gold, outputs)
    assert rules["ALC-01"] == {"expected": 2, "raised": 1, "matched": 1, "precision": 1.0, "recall": 0.5}
    assert rules["TECH-01"] == {"expected": 1, "raised": 0, "matched": 0, "precision": None, "recall": 0.0}
    assert rules["DOC-03"] == {"expected": 0, "raised": 1, "matched": 0, "precision": 0.0, "recall": None}
    assert rules["MCC-02"]["matched"] == 1 and rules["EXC-03"]["precision"] == 0.0
    assert list(rules) == sorted(rules)


def test_evidence_exactness_only_over_matched():
    gold = {
        "A": gold_receipt("A", "flag", exceptions=[("HOUSE-01", ["A-L1", "A-L2"]), ("DOC-03", [])]),
        "B": gold_receipt("B", "flag", exceptions=[("ALC-01", ["B-L1"])]),
    }
    outputs = [
        # HOUSE-01 matched with one line missing; DOC-03 matched exactly; TECH-01 is not in the answers.
        output_row("A", "flag", exceptions=[("HOUSE-01", ["A-L1"]), ("DOC-03", []), ("TECH-01", ["A-L1"])]),
        output_row("B", "pass"),  # ALC-01 not raised: not a matched exception, so not counted here
    ]
    assert evidence_exactness(gold, outputs) == pytest.approx(1 / 2)
    assert evidence_exactness(gold, [output_row("A", "pass"), output_row("B", "pass")]) is None


def test_calibration_buckets():
    gold = {
        "A": gold_receipt(
            "A", "pass", categories={"A-L1": "alcohol", "A-L2": "food_beverage", "A-L3": "gift"}
        )
    }
    lines = [("A-L1", "alcohol", 0.95), ("A-L2", "alcohol", 0.6), ("A-L3", "gift", 0.9)]
    buckets = calibration(gold, [output_row("A", "pass", lines=lines)])
    assert [b["bucket"] for b in buckets] == ["below 0.5", "0.5 to 0.7", "0.7 to 0.9", "0.9 and above"]
    assert [(b["n"], b["n_correct"]) for b in buckets] == [(0, 0), (1, 0), (0, 0), (2, 2)]


def test_retrieval_recall():
    gold = {"A": gold_receipt("A", "flag", exceptions=[("ALC-01", ["A-L1"]), ("DOC-03", [])])}
    assert retrieval_recall(gold, [output_row("A", "flag", retrieved=["ALC-01"])]) == pytest.approx(1 / 2)
    assert retrieval_recall(gold, [{"receipt_id": "A", "disposition": "flag", "line_items": []}]) is None


def test_evaluate_outputs_respects_the_scope():
    gold = {"A": gold_receipt("A", "pass"), "B": gold_receipt("B", "flag", exceptions=[("ALC-01", ["B-L1"])])}
    outputs = [output_row("A", "pass"), output_row("B", "pass")]
    scoped = evaluate_outputs(outputs, gold, scope={"A"})
    assert (scoped["n_receipts"], scoped["n_items"], scoped["dispositions_correct"]) == (1, 1, 1)
    both = evaluate_outputs(outputs, gold, scope={"A", "B"})
    assert both["missed_violations"] == {"count": 1, "of": 1}
    assert both["false_positives"] == {"count": 0, "of": 1}
    assert both["mismatches"][0]["receipt_id"] == "B"


def test_in_scope_is_28_receipts_and_65_items(gold):
    in_scope = [answer for receipt_id, answer in gold.items() if receipt_id not in IN_SCOPE_EXCLUDED]
    assert len(in_scope) == 28
    assert sum(len(answer.categories) for answer in in_scope) == 65
    assert sum(answer.disposition == "pass" for answer in in_scope) == 9
    assert sum(answer.disposition == "flag" for answer in in_scope) == 16


def test_gold_engine_configuration_is_perfect(metrics):
    result = metrics["configurations"]["gold_engine"]
    assert (result["n_receipts"], result["dispositions_correct"]) == (28, 28)
    assert result["false_positives"]["count"] == 0 and result["missed_violations"]["count"] == 0
    assert result["macro_f1"] == 1.0 and result["evidence_exactness"] == 1.0
    assert result["mismatches"] == []


def test_four_configurations_and_the_full_dataset_are_reported(metrics):
    assert list(metrics["configurations"]) == [
        "keyword_only",
        "keyword_engine",
        "model_engine",
        "gold_engine",
    ]
    assert all(c["n_receipts"] == 28 and c["n_items"] == 65 for c in metrics["configurations"].values())
    assert metrics["model_engine_all_32"]["n_receipts"] == 32
    assert metrics["model_engine_timing_4"]["n_receipts"] == 4


def test_keyword_only_has_no_exceptions_to_score(metrics):
    result = metrics["configurations"]["keyword_only"]
    assert result["evidence_exactness"] is None and result["retrieval_recall"] is None
    assert Decimal(str(result["macro_f1"])) < 1


def test_committed_metrics_match_a_fresh_evaluation(metrics):
    import json

    from evaluation.run import METRICS_PATH

    assert json.loads(METRICS_PATH.read_text(encoding="utf-8")) == json.loads(json.dumps(metrics))
