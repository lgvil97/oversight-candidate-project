"""Regional rules: REG-02 and REG-03 replace the meal cap, REG-04 asks for a VAT receipt."""

from decimal import Decimal

import pytest
from factories import decision, make_case, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate

EUR = {"currency": "EUR", "fx_rate_to_usd": "1.08"}


def meal(usd, **overrides):
    return make_case([{"cat": "food_beverage", "usd": str(usd)}], **overrides)


@pytest.mark.parametrize("per_person, violated", [("60.00", False), ("60.01", True)])
def test_apac_cap_reported_as_reg02(policy, per_person, violated):
    result = evaluate(meal(per_person, entity="APAC"), (), policy)
    assert ("REG-02" in violations(result)) == violated
    assert "MEAL-01" not in violations(result)
    assert decision(result, "MEAL-01").outcome == Outcome.NOT_APPLICABLE
    assert "REG-02" in decision(result, "MEAL-01").because
    if violated:
        assert (decision(result, "REG-02").severity, decision(result, "REG-02").line_ids) == ("medium", ())


def test_apac_cap_replaces_the_international_figure_too(policy):
    # $80 abroad would be within MEAL-01's international cap; the APAC cap is 60 either way.
    assert "REG-02" in violations(evaluate(meal("80.00", entity="APAC", **EUR), (), policy))


@pytest.mark.parametrize("eur_pp, violated", [("70.00", False), ("70.01", True)])
def test_reg03_boundary_euro_receipt(policy, eur_pp, violated):
    result = evaluate(
        meal(Decimal(eur_pp) * Decimal("1.08"), entity="EMEA", total_amount=Decimal("10"), **EUR), (), policy
    )
    assert ("REG-03" in violations(result)) == violated
    assert "MEAL-01" not in violations(result)
    assert decision(result, "REG-02").outcome == Outcome.NOT_APPLICABLE


def test_reg03_non_euro_receipt_is_undetermined_then_decided_with_rate(policy):
    case = meal(
        "95.00", employee_country="GB", currency="GBP", fx_rate_to_usd="1.25", total_amount=Decimal("10")
    )
    without_rate = evaluate(case, (), policy)
    assert decision(without_rate, "REG-03").outcome == Outcome.UNDETERMINED
    assert without_rate.disposition == "review"
    # EUR 70 at 1.08 is $75.60, so $95 per person is over the cap; at 1.40 the cap is $98.
    assert "REG-03" in violations(evaluate(case, (), policy, eur_usd_rate=Decimal("1.08")))
    decided = evaluate(case, (), policy, eur_usd_rate=Decimal("1.40"))
    assert decision(decided, "REG-03").outcome == Outcome.SATISFIED


@pytest.mark.parametrize("eur_total, violated", [("50.00", False), ("50.01", True)])
def test_reg04_boundary(policy, eur_total, violated):
    case = make_case(
        [{"cat": "office_supplies", "usd": "54.00"}],
        entity="EMEA",
        submitted_expense_type="Office Supplies",
        total_amount=Decimal(eur_total),
        **EUR,
    )
    result = evaluate(case, (), policy)
    assert ("REG-04" in violations(result)) == violated
    if violated:
        assert (decision(result, "REG-04").severity, decision(result, "REG-04").line_ids) == ("low", ())
        assert result.disposition == "review"


def test_reg04_not_applied_to_non_emea_euro_receipt(policy):
    case = make_case(
        [{"cat": "office_supplies", "usd": "86.40"}], submitted_expense_type="Office Supplies", **EUR
    )
    assert decision(evaluate(case, (), policy), "REG-04").outcome == Outcome.NOT_APPLICABLE


def test_reg04_non_euro_receipt_needs_the_euro_rate(policy):
    case = make_case(
        [{"cat": "office_supplies", "usd": "60.00"}],
        employee_country="GB",
        submitted_expense_type="Office Supplies",
        currency="GBP",
        fx_rate_to_usd="1.25",
    )
    assert decision(evaluate(case, (), policy), "REG-04").outcome == Outcome.UNDETERMINED
    # $60 is EUR 55.56 at 1.08 (above 50) and EUR 46.15 at 1.30 (below).
    assert "REG-04" in violations(evaluate(case, (), policy, eur_usd_rate=Decimal("1.08")))
    assert "REG-04" not in violations(evaluate(case, (), policy, eur_usd_rate=Decimal("1.30")))


def test_gold_emea_receipts_are_within_the_vat_threshold(gold_results):
    for receipt_id in ("RCP-008", "RCP-025", "RCP-031"):
        assert decision(gold_results[receipt_id], "REG-04").outcome == Outcome.SATISFIED


def test_euro_rate_for_the_date_is_taken_from_another_receipt_that_day(policy):
    # One EMEA employee, one day: a euro receipt and a dollar receipt. The euro receipt carries
    # the euro rate for that date, so both are judged against the same cap (EUR 70 = $77).
    from validator.engine.engine import evaluate_batch

    euro = meal("66.00", receipt_id="A", employee_country="FR", currency="EUR", fx_rate_to_usd="1.10")
    dollar = meal(
        "40.00",
        receipt_id="B",
        employee_country="FR",
        merchant_name="Bistro Two",
        transaction_datetime="2026-04-14T19:00:00",
    )
    results = evaluate_batch([euro, dollar], policy)
    for receipt_id in ("A", "B"):
        assert "REG-03" in violations(results[receipt_id]), receipt_id
    assert decision(results["B"], "REG-04").outcome == Outcome.SATISFIED  # $40 is EUR 36.36
    # On its own the dollar receipt still has no euro rate to use.
    assert decision(evaluate(dollar, (), policy), "REG-03").outcome == Outcome.UNDETERMINED


def test_two_euro_rates_on_one_date_are_not_guessed_between(policy):
    from validator.engine.engine import evaluate_batch

    day = {"employee_country": "FR", "submitted_expense_type": "Office Supplies"}
    first = make_case(
        [{"cat": "office_supplies", "usd": "11.00"}],
        receipt_id="A",
        currency="EUR",
        fx_rate_to_usd="1.10",
        **day,
    )
    second = make_case(
        [{"cat": "office_supplies", "usd": "12.00"}],
        receipt_id="B",
        currency="EUR",
        fx_rate_to_usd="1.20",
        **day,
    )
    dollar = make_case([{"cat": "office_supplies", "usd": "58.00"}], receipt_id="C", **day)
    results = evaluate_batch([first, second, dollar], policy)
    assert decision(results["C"], "REG-04").outcome == Outcome.UNDETERMINED
