"""Alcohol: one decision table picks the governing rule (REG-01, ALC-03, ALC-02 or ALC-01)."""

from decimal import Decimal

import pytest
from factories import decision, make_case, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate
from validator.engine.facts import derive_facts

ALCOHOL_RULES = ("ALC-01", "ALC-02", "ALC-03", "REG-01")

# entity, MCC, declared type, attendee count -> the rule that governs the alcohol on the receipt
REGIME_TABLE = [
    ("APAC", "5812", "Client Entertainment", 3, "REG-01"),  # APAC: never, even at a client dinner
    ("APAC", "5921", "Client Entertainment", 3, "REG-01"),  # APAC replaces the retail rule too
    ("GLOBAL", "5411", "Office Supplies", None, "ALC-03"),  # supermarket: retail
    ("GLOBAL", "5921", "Client Entertainment", 6, "ALC-03"),  # liquor store: retail whatever the context
    ("GLOBAL", "5813", "Client Entertainment", 2, "ALC-02"),  # a bar is on-premise, never retail (MCC-03)
    ("GLOBAL", "5812", "Client Entertainment", 1, "ALC-01"),  # one attendee is not an entertainment context
    ("GLOBAL", "5812", "Client Entertainment", None, "ALC-01"),  # no attendee count recorded
    ("GLOBAL", "5812", "Client Entertainment", 0, "ALC-01"),  # a count of zero is not a count
    ("GLOBAL", "5812", "Client Entertainment", -1, "ALC-01"),
    ("GLOBAL", "5812", "Meals - Team", 4, "ALC-01"),  # a team meal, however many attend
    ("GLOBAL", "7011", "Meals - Individual", None, "ALC-01"),  # hotel: on-premise
    ("EMEA", "5812", "Meals - Individual", None, "ALC-01"),  # EMEA has no alcohol rule of its own
]


def alcohol_case(entity, mcc, typ, att, alcohol_usd="20.00"):
    lines = [{"cat": "food_beverage", "usd": "30.00"}, {"cat": "alcohol", "usd": alcohol_usd}]
    return make_case(lines, entity=entity, mcc=mcc, submitted_expense_type=typ, attendee_count=att)


@pytest.mark.parametrize("entity, mcc, typ, att, expected", REGIME_TABLE)
def test_alcohol_regime(policy, entity, mcc, typ, att, expected):
    case = alcohol_case(entity, mcc, typ, att)
    assert derive_facts(case, (), policy).alcohol_regime == expected
    result = evaluate(case, (), policy)
    for rule_id in ALCOHOL_RULES:
        if rule_id != expected:
            assert decision(result, rule_id).outcome == Outcome.NOT_APPLICABLE or (
                # ALC-01 is satisfied, not silent, when it is the rule that permits the alcohol.
                (rule_id, expected) == ("ALC-01", "ALC-02")
                and decision(result, rule_id).outcome == Outcome.SATISFIED
            )
    if expected != "ALC-02":
        governing = decision(result, expected)
        assert governing.outcome == Outcome.VIOLATED
        assert governing.line_ids == ("T-001-L2",)


@pytest.mark.parametrize("entity, mcc, typ, att, expected", REGIME_TABLE)
@pytest.mark.parametrize("alcohol_usd", ["20.00", "500.00"])
def test_exactly_one_alcohol_rule_can_fire(policy, entity, mcc, typ, att, expected, alcohol_usd):
    result = evaluate(alcohol_case(entity, mcc, typ, att, alcohol_usd), (), policy)
    fired = [rule_id for rule_id in ALCOHOL_RULES if rule_id in violations(result)]
    assert len(fired) <= 1
    if fired:
        assert fired == [expected]
    else:
        assert expected == "ALC-02"  # permitted and within the per-attendee cap


def test_governing_rule_is_named_when_another_rule_stands_down(policy):
    result = evaluate(alcohol_case("APAC", "5812", "Meals - Individual", None), (), policy)
    assert "REG-01" in decision(result, "ALC-01").because


@pytest.mark.parametrize("per_attendee, violated", [("30.00", False), ("30.01", True)])
def test_alc02_boundary(policy, per_attendee, violated):
    case = alcohol_case(
        "GLOBAL", "5812", "Client Entertainment", 2, alcohol_usd=str(Decimal(per_attendee) * 2)
    )
    result = evaluate(case, (), policy)
    assert ("ALC-02" in violations(result)) == violated
    assert "ALC-01" not in violations(result)
    if violated:
        assert decision(result, "ALC-02").severity == "medium"
        assert decision(result, "ALC-02").line_ids == ("T-001-L2",)


def test_alc02_sums_every_alcohol_line(policy):
    lines = [
        {"cat": "alcohol", "usd": "40.00"},
        {"cat": "alcohol", "usd": "20.01"},
        {"cat": "food_beverage", "usd": "30"},
    ]
    case = make_case(lines, submitted_expense_type="Client Entertainment", attendee_count=2)
    assert decision(evaluate(case, (), policy), "ALC-02").line_ids == ("T-001-L1", "T-001-L2")


def test_no_alcohol_means_no_alcohol_rule_applies(policy):
    case = make_case([{"cat": "food_beverage", "usd": "30.00"}])
    assert derive_facts(case, (), policy).alcohol_regime is None
    result = evaluate(case, (), policy)
    assert all(decision(result, rule_id).outcome == Outcome.NOT_APPLICABLE for rule_id in ALCOHOL_RULES)


def test_uncertain_alcohol_line_is_left_out(policy):
    case = make_case(
        [{"cat": "food_beverage", "usd": "30.00"}, {"cat": "alcohol", "usd": "9.00", "conf": "0.4"}]
    )
    assert derive_facts(case, (), policy).alcohol_regime is None
    assert not set(ALCOHOL_RULES) & set(violations(evaluate(case, (), policy)))


def test_named_case_rcp_016(gold_case):
    _, result = gold_case("RCP-016")
    reg01 = decision(result, "REG-01")
    assert (reg01.outcome, reg01.severity, reg01.line_ids) == (Outcome.VIOLATED, "high", ("RCP-016-L2",))
    assert decision(result, "ALC-01").outcome == Outcome.NOT_APPLICABLE
    assert result.disposition == "flag"


def test_gold_alcohol_outcomes(gold_results):
    expected = {
        "RCP-010": "ALC-01", "RCP-025": "ALC-01", "RCP-011": "ALC-03", "RCP-014": "ALC-03",
        "RCP-015": "ALC-02", "RCP-016": "REG-01", "RCP-002": None,
    }  # fmt: skip
    for receipt_id, rule_id in expected.items():
        fired = [r for r in ALCOHOL_RULES if r in violations(gold_results[receipt_id])]
        assert fired == ([rule_id] if rule_id else []), receipt_id
