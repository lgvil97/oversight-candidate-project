"""Stage 3: the retriever selects the rules that could apply. It must never cost the engine
a finding: results over the retrieved rules equal results over all rules."""

import itertools
import random

import pytest
from factories import make_case
from synthetic_cases import SCENARIOS

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate_batch
from validator.retriever import retrieve

FINDINGS = (Outcome.VIOLATED, Outcome.SIGNAL, Outcome.UNDETERMINED)


def retrieved_ids(policy):
    return lambda case: [rule.rule_id for rule in retrieve(case.receipt, case.items, policy)]


def findings(result):
    return {(d.rule_id, d.outcome, d.severity, d.line_ids) for d in result.decisions if d.outcome in FINDINGS}


def assert_equivalent(cases, policy):
    over_all = evaluate_batch(cases, policy)
    over_retrieved = evaluate_batch(cases, policy, select=retrieved_ids(policy))
    for receipt_id, full in over_all.items():
        narrowed = over_retrieved[receipt_id]
        assert findings(narrowed) == findings(full), receipt_id
        assert narrowed.disposition == full.disposition, receipt_id


def test_retrieval_never_changes_the_result(gold_cases, policy):
    assert_equivalent(gold_cases, policy)


@pytest.mark.parametrize("name, rule_id, cases", SCENARIOS, ids=[name for name, _, _ in SCENARIOS])
def test_retrieval_equivalence_on_synthetic_cases(policy, name, rule_id, cases):
    assert_equivalent(cases, policy)
    first = cases[0]
    assert rule_id in retrieved_ids(policy)(first)


def sweep_cases(policy):
    """Every category under every declared type and entity, with the other attributes drawn
    independently from their values by a seeded generator."""
    rng = random.Random(41)
    declared = [*policy.tables.doc03_coverage, "Training"]
    kinds = [
        "none",
        "none",
        "mobile_handset",
        "prescription_medication",
        "entertainment_venue",
        "essential_toiletry",
    ]
    recipient_types = [None, None, "client", "employee", "government_official", "unclear"]
    cases = []
    for number, (category, declared_type, entity) in enumerate(
        itertools.product(policy.tables.categories, declared, ["GLOBAL", "APAC", "EMEA"])
    ):
        recipient_type = rng.choice(recipient_types)
        recipient = (
            {"name": "R. Delgado", "type": recipient_type, "quote": "for R. Delgado"}
            if recipient_type
            else None
        )
        line = {
            "cat": category,
            "usd": rng.choice(["8.00", "30.00", "76.00", "160.00", "250.00"]),
            "kind": rng.choice(kinds),
            "recipient": recipient,
            "conf": rng.choice(["1.0", "0.9", "0.9", "0.3"]),
        }
        on_trip = rng.random() < 0.6
        missing = rng.choice(
            [{}, {}, {}, {"merchant_name": None}, {"currency": "EUR", "fx_rate_to_usd": None}]
        )
        cases.append(
            make_case(
                [line, {"cat": "service_fee", "usd": "3.00"}],
                receipt_id=f"S-{number:04d}",
                employee_id=f"E-{number:04d}",
                entity=entity,
                submitted_expense_type=declared_type,
                mcc=rng.choice(["5812", "5921", "5411", "9999", "5813"]),
                pre_approval_ref=rng.choice([None, None, "PA-1", "VP-1", "MA-1", "BD-1", "ZZ-1"]),
                attendee_count=rng.choice([None, 0, 1, 2, 5]),
                trip_id="TRIP-1" if on_trip else None,
                trip_nights=rng.choice([1, 3, 4, 6]) if on_trip else None,
                itemized=rng.random() < 0.85,
                transaction_datetime=f"2026-04-14T{rng.choice(['02', '12', '19'])}:30:00",
                **missing,
            )
        )
    # The alcohol decision table needs several attributes to line up, so it gets its own block.
    alcohol_grid = itertools.product(
        ["GLOBAL", "APAC", "EMEA"], ["5812", "5921"], [None, 2, 5], ["20.00", "250.00"]
    )
    for number, (entity, mcc, attendee_count, usd) in enumerate(alcohol_grid):
        cases.append(
            make_case(
                [{"cat": "food_beverage", "usd": "30.00"}, {"cat": "alcohol", "usd": usd}],
                receipt_id=f"A-{number:04d}",
                employee_id=f"E-A{number:04d}",
                entity=entity,
                mcc=mcc,
                submitted_expense_type="Client Entertainment",
                attendee_count=attendee_count,
            )
        )
    return cases


def test_retrieval_equivalence_on_a_sweep(policy):
    cases = sweep_cases(policy)
    assert len(cases) == 21 * 10 * 3 + 36
    assert_equivalent(cases, policy)


def test_the_sweep_exercises_every_rule(policy):
    # The equivalence test only has teeth for a rule that raises something in the sweep.
    # TIME-03 needs two receipts by one employee (covered by the scenarios) and TIME-04 never applies.
    raised = {
        rule_id
        for result in evaluate_batch(sweep_cases(policy), policy).values()
        for rule_id, *_ in findings(result)
    }
    raising = {rule_id for rule_id, spec in policy.rules.items() if spec.kind != "mechanic"}
    assert raised == raising - {"TIME-03", "TIME-04"}


def test_retrieval_recall_on_gold(gold_cases, gold, policy):
    for case in gold_cases:
        answer = gold[case.receipt.receipt_id]
        expected = {e.rule_id for e in answer.exceptions} | set(answer.signals)
        assert expected <= set(retrieved_ids(policy)(case)), case.receipt.receipt_id


def test_retrieval_narrows(gold_case, policy):
    case, _ = gold_case("RCP-003")
    ids = retrieved_ids(policy)(case)
    assert len(ids) < 15
    assert not {"ALC-01", "ALC-02", "ALC-03", "REG-01"} & set(ids)
    assert "TECH-02" in ids  # a computer accessory is on the receipt


def test_retrieved_rule_carries_policy_text(gold_case, policy):
    case, _ = gold_case("RCP-014")
    by_id = {rule.rule_id: rule for rule in retrieve(case.receipt, case.items, policy)}
    assert "never" in by_id["ALC-03"].text
    assert by_id["ALC-03"].doc == "meals-and-entertainment-policy.md"
    assert "alcohol" in by_id["ALC-03"].why
    assert "RCP-014-L4" in by_id["ALC-03"].why
    assert by_id["DOC-01"].why == "applies to every receipt"
    assert "5411" in by_id["MCC-02"].why


def test_mechanics_are_never_retrieved(gold_cases, policy):
    mechanics = {rule_id for rule_id, spec in policy.rules.items() if spec.kind == "mechanic"}
    for case in gold_cases:
        assert not mechanics & set(retrieved_ids(policy)(case))


def test_rules_come_back_sorted_and_once(gold_cases, policy):
    for case in gold_cases:
        ids = retrieved_ids(policy)(case)
        assert ids == sorted(set(ids))


def test_only_confident_items_trigger_item_rules(policy):
    case = make_case(
        [{"cat": "food_beverage", "usd": "20.00"}, {"cat": "alcohol", "usd": "9.00", "conf": "0.2"}],
        trip_id="TRIP-1",
        trip_nights=2,
    )
    ids = retrieved_ids(policy)(case)
    assert "EXC-03" in ids
    assert not {"ALC-01", "ALC-02", "ALC-03"} & set(ids)
    confident = make_case([{"cat": "alcohol", "usd": "9.00"}])
    assert "EXC-03" not in retrieved_ids(policy)(confident)
    assert "ALC-01" in retrieved_ids(policy)(confident)


def test_regional_rules_are_retrieved_by_entity(policy):
    meal = [{"cat": "food_beverage", "usd": "20.00"}]
    assert "REG-02" in retrieved_ids(policy)(make_case(meal, entity="APAC"))
    assert "MEAL-01" not in retrieved_ids(policy)(make_case(meal, entity="APAC"))
    assert {"REG-03", "REG-04"} <= set(retrieved_ids(policy)(make_case(meal, entity="EMEA")))
    assert "MEAL-01" in retrieved_ids(policy)(make_case(meal))
