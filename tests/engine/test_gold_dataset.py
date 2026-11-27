"""With the correct categories, the engine must reproduce every expected exception, its
severity and line items, every review signal and the disposition, for all 32 receipts."""

import random

import pytest
from factories import signal_ids, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate_batch
from validator.engine.facts import Case

ALL_32 = [f"RCP-{n:03d}" for n in range(1, 33)]
PASS_RECEIPTS = [f"RCP-{n:03d}" for n in range(1, 10)]


@pytest.mark.parametrize("receipt_id", ALL_32)
def test_engine_reproduces_gold(receipt_id, gold_results, gold):
    result, answer = gold_results[receipt_id], gold[receipt_id]
    raised = {(d.rule_id, d.severity, d.line_ids) for d in result.decisions if d.outcome == "VIOLATED"}
    assert raised == {(e.rule_id, e.severity, e.line_ids) for e in answer.exceptions}
    assert {d.rule_id for d in result.decisions if d.outcome == "SIGNAL"} == set(answer.signals)
    assert result.disposition == answer.disposition


def test_the_dataset_has_these_32_receipts(gold):
    assert sorted(gold) == ALL_32


def test_pass_receipts_raise_nothing(gold_results, gold):
    for receipt_id in PASS_RECEIPTS:
        assert gold[receipt_id].disposition == "pass"
        result = gold_results[receipt_id]
        assert not violations(result), receipt_id
        assert not signal_ids(result), receipt_id
        assert not [d for d in result.decisions if d.outcome == Outcome.UNDETERMINED], receipt_id


def test_nothing_in_the_dataset_is_left_undecided(gold_results):
    undecided = [
        (receipt_id, d.rule_id)
        for receipt_id, result in gold_results.items()
        for d in result.decisions
        if d.outcome == Outcome.UNDETERMINED
    ]
    assert not undecided


def test_order_does_not_matter(gold_cases, gold_results, policy):
    rng = random.Random(20260427)
    shuffled = []
    for case in gold_cases:
        lines, items = list(case.receipt.line_items), list(case.items)
        rng.shuffle(lines)
        rng.shuffle(items)
        receipt = case.receipt.model_copy(update={"line_items": tuple(lines)})
        shuffled.append(Case(receipt=receipt, items=tuple(items)))
    rng.shuffle(shuffled)
    assert [c.receipt.receipt_id for c in shuffled] != [c.receipt.receipt_id for c in gold_cases]
    assert evaluate_batch(shuffled, policy) == gold_results


def test_same_input_twice_gives_the_same_result(gold_cases, gold_results, policy):
    assert evaluate_batch(gold_cases, policy) == gold_results
