"""Structural invariants, checked on the dataset and on the synthetic scenarios."""

import pytest
from factories import violations
from synthetic_cases import NEVER_IN_THE_ANSWERS, SCENARIOS

from validator.engine.decision import Outcome
from validator.engine.disposition import disposition
from validator.engine.engine import evaluate_batch
from validator.engine.registry import implementations


@pytest.fixture(scope="module")
def synthetic_results(policy):
    """(cases, results) for every scenario."""
    return [(cases, evaluate_batch(cases, policy)) for _, _, cases in SCENARIOS]


@pytest.fixture(scope="module")
def all_results(gold_cases, gold_results, synthetic_results):
    """Every (case, result) pair: the 32 receipts and every synthetic case."""
    pairs = [(case, gold_results[case.receipt.receipt_id]) for case in gold_cases]
    for cases, results in synthetic_results:
        pairs += [(case, results[case.receipt.receipt_id]) for case in cases]
    return pairs


@pytest.mark.parametrize("name, rule_id, cases", SCENARIOS, ids=[name for name, _, _ in SCENARIOS])
def test_scenario_raises_its_rule(policy, name, rule_id, cases):
    results = evaluate_batch(cases, policy)
    assert rule_id in violations(results[cases[0].receipt.receipt_id])


def test_every_rule_missing_from_the_answers_has_a_scenario(gold):
    in_answers = {e.rule_id for answer in gold.values() for e in answer.exceptions}
    assert not NEVER_IN_THE_ANSWERS & in_answers
    assert NEVER_IN_THE_ANSWERS <= {rule_id for _, rule_id, _ in SCENARIOS}


def test_every_exception_rule_fires_somewhere(policy, all_results):
    fired = {rule_id for _, result in all_results for rule_id in violations(result)}
    assert fired == {rule_id for rule_id, spec in policy.rules.items() if spec.kind == "exception"}


def test_one_decision_per_rule_everywhere(policy, all_results):
    expected = sorted(implementations(policy))
    for case, result in all_results:
        assert [d.rule_id for d in result.decisions] == expected, case.receipt.receipt_id


def test_receipt_scope_rules_cite_nothing(policy, all_results):
    for _, result in all_results:
        for d in result.decisions:
            if policy.rules[d.rule_id].scope == "receipt" or d.outcome != Outcome.VIOLATED:
                assert d.line_ids == ()
            else:
                assert d.line_ids


def test_no_cited_line_is_a_service_fee(policy, all_results):
    for case, result in all_results:
        fees = {item.line_id for item in case.items if item.category == "service_fee"}
        uncertain = {
            item.line_id for item in case.items if item.confidence < policy.params.exc03_min_confidence
        }
        cited = {line_id for d in result.decisions for line_id in d.line_ids}
        assert not cited & fees, case.receipt.receipt_id
        assert not cited & uncertain, case.receipt.receipt_id
        assert cited <= {line.line_id for line in case.receipt.line_items}


def test_severity_is_set_exactly_on_exceptions(policy, all_results):
    for _, result in all_results:
        for d in result.decisions:
            assert (d.severity is not None) == (d.outcome == Outcome.VIOLATED)
            assert d.because


def test_disposition_follows_from_the_decisions(all_results):
    for _, result in all_results:
        assert result.disposition == disposition(result.decisions)
