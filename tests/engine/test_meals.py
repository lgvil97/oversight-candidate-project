"""MEAL-01 and MEAL-02: what counts as meal spend, per person, per day, and which cap."""

from decimal import Decimal

import pytest
from factories import decision, make_case, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate, evaluate_batch
from validator.engine.facts import derive_facts, meal_basics

FOOD = {"cat": "food_beverage", "usd": "30.00"}


def meal(usd, **overrides):
    return make_case([{"cat": "food_beverage", "usd": usd}], **overrides)


def test_meal_spend_excludes_non_meal_lines(policy):
    # RCP-022's shape: a lunch and a gift on one Client Entertainment receipt.
    case = make_case(
        [{"cat": "food_beverage", "usd": "68.00"}, {"cat": "gift", "usd": "45.00"}],
        submitted_expense_type="Client Entertainment",
        attendee_count=2,
    )
    facts = derive_facts(case, (), policy)
    assert (facts.is_meal_receipt, facts.meal_spend_usd, facts.per_person_usd) == (
        True,
        Decimal("68.00"),
        Decimal("34"),
    )


def test_meal_spend_counts_food_alcohol_and_gratuity(policy):
    lines = [
        FOOD,
        {"cat": "alcohol", "usd": "10.00"},
        {"cat": "service_fee", "usd": "5.00"},
        {"cat": "tobacco", "usd": "11.50"},
    ]
    assert derive_facts(make_case(lines), (), policy).meal_spend_usd == Decimal("45.00")


def test_non_itemized_meal_uses_full_total(policy):
    # RCP-023's shape.
    case = make_case(
        [{"cat": "other", "usd": "186.00"}],
        itemized=False,
        submitted_expense_type="Meals - Team",
        attendee_count=3,
    )
    assert meal_basics(case, policy) == (True, Decimal("186.00"), Decimal("62"))


def test_receipt_declared_as_something_else_is_not_a_meal_receipt(policy):
    case = make_case([FOOD], submitted_expense_type="Office Supplies")
    assert derive_facts(case, (), policy).is_meal_receipt is False
    assert decision(evaluate(case, (), policy), "MEAL-01").outcome == Outcome.NOT_APPLICABLE


def test_meal_type_with_no_food_or_drink_is_not_a_meal_receipt(policy):
    case = make_case([{"cat": "tobacco", "usd": "200.00"}])
    assert derive_facts(case, (), policy).is_meal_receipt is False
    assert not {"MEAL-01", "MEAL-02"} & set(violations(evaluate(case, (), policy)))


@pytest.mark.parametrize(
    "per_person, cur, country, violated",
    [
        ("75.00", "USD", "US", False),
        ("75.01", "USD", "US", True),
        ("100.00", "EUR", "US", False),
        ("100.01", "EUR", "US", True),
    ],
)
def test_meal01_boundary(policy, per_person, cur, country, violated):
    fx = "1" if cur == "USD" else "1.08"
    result = evaluate(meal(per_person, currency=cur, fx_rate_to_usd=fx, employee_country=country), (), policy)
    assert ("MEAL-01" in violations(result)) == violated
    if violated:
        assert decision(result, "MEAL-01").severity == "medium"
        assert decision(result, "MEAL-01").line_ids == ()


def test_meal01_is_per_person(policy):
    assert "MEAL-01" not in violations(evaluate(meal("150.00", attendee_count=2), (), policy))
    assert "MEAL-01" in violations(evaluate(meal("150.02", attendee_count=2), (), policy))


def test_meal_day_sums_across_merchants(policy):
    lunch = meal("40.00", receipt_id="A", merchant_name="Cafe One")
    dinner = meal(
        "40.00", receipt_id="B", merchant_name="Bistro Two", transaction_datetime="2026-04-14T19:00:00"
    )
    results = evaluate_batch([lunch, dinner], policy)
    for receipt_id in ("A", "B"):
        meal01 = decision(results[receipt_id], "MEAL-01")
        assert (meal01.outcome, meal01.line_ids) == (Outcome.VIOLATED, ())
    assert derive_facts(lunch, (dinner,), policy).meal_day.receipt_ids == ("A", "B")


def test_meals_on_different_days_or_by_different_employees_are_not_added(policy):
    lunch = meal("40.00", receipt_id="A")
    next_day = meal("40.00", receipt_id="B", transaction_datetime="2026-04-15T12:30:00")
    colleague = meal("40.00", receipt_id="C", employee_id="E-OTHER")
    results = evaluate_batch([lunch, next_day, colleague], policy)
    assert not any("MEAL-01" in violations(r) for r in results.values())


def test_a_non_meal_receipt_on_the_same_day_is_not_added(policy):
    lunch = meal("40.00", receipt_id="A")
    supplies = make_case(
        [{"cat": "food_beverage", "usd": "60.00"}], receipt_id="B", submitted_expense_type="Office Supplies"
    )
    assert "MEAL-01" not in violations(evaluate_batch([lunch, supplies], policy)["A"])


def test_mixed_day_uses_higher_cap(policy):
    domestic = meal("50.00", receipt_id="A")
    international = meal("45.00", receipt_id="B", currency="EUR", fx_rate_to_usd="1.08")
    results = evaluate_batch([domestic, international], policy)
    assert "MEAL-01" not in violations(results["A"])
    assert "MEAL-01" not in violations(results["B"])
    assert derive_facts(domestic, (international,), policy).meal_day.cap_usd == Decimal("100")


def test_attendee_count_zero_is_not_recorded(policy):
    result = evaluate(meal("151.00", submitted_expense_type="Meals - Team", attendee_count=0), (), policy)
    facts = derive_facts(meal("151.00", submitted_expense_type="Meals - Team", attendee_count=0), (), policy)
    assert facts.attendees is None
    assert facts.per_person_usd == Decimal("151.00")
    assert "MEAL-02" in violations(result)


@pytest.mark.parametrize(
    "total, att, violated", [("150.00", None, False), ("150.01", None, True), ("150.01", 3, False)]
)
def test_meal02_boundary(policy, total, att, violated):
    result = evaluate(meal(total, submitted_expense_type="Meals - Team", attendee_count=att), (), policy)
    assert ("MEAL-02" in violations(result)) == violated
    if violated:
        assert decision(result, "MEAL-02").severity == "low"
        assert decision(result, "MEAL-02").line_ids == ()


def test_meal02_uses_the_receipt_total_not_the_meal_spend(policy):
    # $100 of food and a $60 gift: meal spend is 100, the receipt total is 160.
    case = make_case([{"cat": "food_beverage", "usd": "100.00"}, {"cat": "gift", "usd": "60.00"}])
    assert "MEAL-02" in violations(evaluate(case, (), policy))


def test_gold_meal_figures(gold_cases, policy):
    expected = {"RCP-002": "58.50", "RCP-007": "53.00", "RCP-015": "214.80", "RCP-016": "21.78"}
    by_id = {case.receipt.receipt_id: case for case in gold_cases}
    for receipt_id, per_person in expected.items():
        assert derive_facts(by_id[receipt_id], (), policy).per_person_usd == Decimal(per_person), receipt_id
