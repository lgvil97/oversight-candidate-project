"""DOC-01 to DOC-04 (receipt-documentation-requirements.md)."""

import pytest
from factories import decision, make_case, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate

OFFICE = {"submitted_expense_type": "Office Supplies", "mcc": "5943"}
PAPER = {"cat": "office_supplies", "usd": "12.00"}


@pytest.mark.parametrize(
    "total, itemized, violated",
    [("75.00", False, False), ("75.01", False, True), ("500.00", True, False)],
)
def test_doc01_boundary(policy, total, itemized, violated):
    line = {"cat": "other" if not itemized else "office_supplies", "usd": total}
    result = evaluate(make_case([line], itemized=itemized, **OFFICE), (), policy)
    assert ("DOC-01" in violations(result)) == violated
    if violated:
        assert decision(result, "DOC-01").line_ids == ()
        assert decision(result, "DOC-01").severity == "medium"


def test_doc01_non_itemized_receipt_with_no_total_cannot_be_decided(policy):
    case = make_case(
        [{"cat": "other", "usd": "90.00"}], itemized=False, total_amount=None, total_amount_usd=None, **OFFICE
    )
    result = evaluate(case, (), policy)
    assert decision(result, "DOC-01").outcome == Outcome.UNDETERMINED
    assert "DOC-02" in violations(result)


def test_doc02_missing_fields_do_not_crash(policy):
    result = evaluate(make_case([PAPER], merchant_name=None, transaction_datetime=None, **OFFICE), (), policy)
    doc02 = decision(result, "DOC-02")
    assert doc02.outcome == Outcome.VIOLATED
    assert doc02.line_ids == ()
    assert "merchant name" in doc02.because and "transaction date" in doc02.because
    assert result.disposition == "flag"


@pytest.mark.parametrize("field", ["merchant_name", "transaction_datetime", "total_amount"])
def test_doc02_each_missing_field_alone(policy, field):
    result = evaluate(make_case([PAPER], **{field: None}, **OFFICE), (), policy)
    assert "DOC-02" in violations(result)


def test_doc02_blank_merchant_name_counts_as_missing(policy):
    assert "DOC-02" in violations(evaluate(make_case([PAPER], merchant_name="  ", **OFFICE), (), policy))


def test_doc02_complete_receipt(policy):
    assert decision(evaluate(make_case([PAPER], **OFFICE), (), policy), "DOC-02").outcome == Outcome.SATISFIED


def test_doc04_foreign_currency_without_rate(policy):
    case = make_case([PAPER], currency="EUR", fx_rate_to_usd=None, **OFFICE)
    result = evaluate(case, (), policy)
    assert decision(result, "DOC-04").outcome == Outcome.VIOLATED
    assert decision(result, "DOC-04").line_ids == ()


def test_doc04_missing_currency(policy):
    assert "DOC-04" in violations(evaluate(make_case([PAPER], currency=None, **OFFICE), (), policy))


@pytest.mark.parametrize("currency, rate", [("USD", "1"), ("USD", None), ("EUR", "1.08")])
def test_doc04_satisfied(policy, currency, rate):
    case = make_case([PAPER], currency=currency, fx_rate_to_usd=rate, **OFFICE)
    assert "DOC-04" not in violations(evaluate(case, (), policy))


def test_doc03_fires_when_nothing_is_covered(policy):
    # RCP-017's shape: a massage and its gratuity declared as Lodging.
    case = make_case(
        [{"cat": "personal_care", "usd": "120.00"}, {"cat": "service_fee", "usd": "20.00"}],
        submitted_expense_type="Lodging",
    )
    doc03 = decision(evaluate(case, (), policy), "DOC-03")
    assert (doc03.outcome, doc03.severity, doc03.line_ids) == (Outcome.VIOLATED, "medium", ())


def test_doc03_silent_when_only_other_remains(policy):
    # RCP-023's shape: a non-itemized meal is one `other` line, which the test ignores.
    case = make_case(
        [{"cat": "other", "usd": "186.00"}], itemized=False, submitted_expense_type="Meals - Team"
    )
    assert decision(evaluate(case, (), policy), "DOC-03").outcome == Outcome.NOT_APPLICABLE


def test_doc03_covered_but_not_reimbursable(policy):
    # RCP-019's shape: a tablet declared as Computer Equipment is correctly declared.
    case = make_case(
        [{"cat": "personal_electronics", "usd": "600.00"}], submitted_expense_type="Computer Equipment"
    )
    result = evaluate(case, (), policy)
    assert decision(result, "DOC-03").outcome == Outcome.SATISFIED
    assert "TECH-01" in violations(result)


def test_doc03_one_covered_item_is_enough(policy):
    case = make_case([{"cat": "tobacco", "usd": "11.50"}, {"cat": "food_beverage", "usd": "5.75"}])
    assert "DOC-03" not in violations(evaluate(case, (), policy))


def test_doc03_ignores_uncertain_items(policy):
    case = make_case(
        [{"cat": "food_beverage", "usd": "9.00", "conf": "0.2"}, {"cat": "tobacco", "usd": "11.50"}]
    )
    assert "DOC-03" in violations(evaluate(case, (), policy))


def test_doc03_unknown_declared_type_cannot_be_decided(policy):
    case = make_case([PAPER], submitted_expense_type="Training")
    result = evaluate(case, (), policy)
    assert decision(result, "DOC-03").outcome == Outcome.UNDETERMINED
    assert result.disposition == "review"


def test_doc01_works_out_the_usd_total_from_the_rate_when_it_is_not_recorded(policy):
    # EUR 100 at 1.10 is $110, above the threshold, with no USD total on the record.
    case = make_case(
        [{"cat": "other", "usd": "110.00"}],
        itemized=False,
        currency="EUR",
        fx_rate_to_usd="1.10",
        total_amount="100",
        total_amount_usd=None,
        **OFFICE,
    )
    assert decision(evaluate(case, (), policy), "DOC-01").outcome == Outcome.VIOLATED


@pytest.mark.parametrize("total, violated", [("75.00", False), ("75.01", True), ("5000.00", True)])
def test_doc01_itemized_receipt_that_lists_no_items_is_not_itemized(policy, total, violated):
    # Marked as itemized but with nothing on it: its contents cannot be audited either.
    case = make_case([], total_amount=total, total_amount_usd=total, **OFFICE)
    result = evaluate(case, (), policy)
    assert ("DOC-01" in violations(result)) == violated
    assert result.disposition == ("flag" if violated else "pass")
