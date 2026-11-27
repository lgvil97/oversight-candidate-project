"""Transaction pattern rules: TIME-01, TIME-02 and TIME-04 are review signals; TIME-03
(split transactions) is an exception that replaces the threshold rule it splits around."""

import pytest
from factories import decision, make_case, signal_ids, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate, evaluate_batch
from validator.engine.facts import derive_facts

LUNCH = {"merchant_name": "Copper Skillet", "transaction_datetime": "2026-04-27T12:10:00"}
DINNER = {"merchant_name": "Copper Skillet", "transaction_datetime": "2026-04-27T19:40:00"}


def meal(usd, receipt_id, **overrides):
    return make_case([{"cat": "food_beverage", "usd": usd}], receipt_id=receipt_id, **overrides)


def time03(results, receipt_id):
    return decision(results[receipt_id], "TIME-03")


def test_gold_rcp_020_021(gold_results):
    for receipt_id in ("RCP-020", "RCP-021"):
        result = gold_results[receipt_id]
        split = decision(result, "TIME-03")
        assert (split.outcome, split.severity, split.line_ids) == (Outcome.VIOLATED, "high", ())
        assert decision(result, "MEAL-01").outcome == Outcome.NOT_APPLICABLE
        assert "TIME-03" in decision(result, "MEAL-01").because
        assert result.disposition == "flag"


@pytest.mark.parametrize("hhmm, sig", [("00:00", True), ("04:59", True), ("05:00", False), ("23:59", False)])
def test_time01_window(policy, hhmm, sig):
    case = meal("14.00", "A", transaction_datetime=f"2026-05-07T{hhmm}:00", trip_id="TRIP-1", trip_nights=2)
    result = evaluate(case, (), policy)
    assert ("TIME-01" in signal_ids(result)) == sig
    assert result.disposition == ("review" if sig else "pass")


def test_time01_without_a_transaction_time(policy):
    result = evaluate(meal("14.00", "A", transaction_datetime=None), (), policy)
    assert decision(result, "TIME-01").outcome == Outcome.NOT_APPLICABLE


@pytest.mark.parametrize(
    "declared, trip, sig",
    [
        ("Meals - Individual", None, True),  # RCP-030
        ("Lodging", None, True),
        ("Travel - Other", None, True),
        ("Meals - Team", None, False),  # RCP-007: team meals often happen without travel
        ("Client Entertainment", None, False),
        ("Office Supplies", None, False),
        ("Meals - Individual", "TRIP-1", False),
    ],
)
def test_time02_only_individual_travel_types(policy, declared, trip, sig):
    case = meal("14.00", "A", submitted_expense_type=declared, trip_id=trip, trip_nights=2 if trip else None)
    assert ("TIME-02" in signal_ids(evaluate(case, (), policy))) == sig


def test_time04_never_applies_because_trip_records_hold_no_dates(policy):
    saturday = meal("14.00", "A", transaction_datetime="2026-05-09T13:00:00", trip_id="TRIP-1", trip_nights=2)
    assert decision(evaluate(saturday, (), policy), "TIME-04").outcome == Outcome.NOT_APPLICABLE


def test_meal_split(policy):
    results = evaluate_batch([meal("40.00", "A", **LUNCH), meal("40.00", "B", **DINNER)], policy)
    for receipt_id in ("A", "B"):
        assert time03(results, receipt_id).outcome == Outcome.VIOLATED
        assert "MEAL-01" not in violations(results[receipt_id])
    assert derive_facts(
        meal("40.00", "A", **LUNCH), (meal("40.00", "B", **DINNER),), policy
    ).split.receipt_ids == ("A", "B")


@pytest.mark.parametrize("second, split", [("37.50", False), ("37.51", True)])
def test_split_needs_the_total_above_the_threshold(policy, second, split):
    results = evaluate_batch([meal("37.50", "A", **LUNCH), meal(second, "B", **DINNER)], policy)
    assert ("TIME-03" in violations(results["A"])) == split
    assert not {"MEAL-01"} & set(violations(results["A"]))


def test_split_with_third_receipt_elsewhere(policy):
    # Two receipts split at one merchant; a third meal that day at another merchant.
    elsewhere = meal("20.00", "C", merchant_name="Bluebird Cafe", transaction_datetime="2026-04-27T15:00:00")
    results = evaluate_batch([meal("40.00", "A", **LUNCH), meal("40.00", "B", **DINNER), elsewhere], policy)
    for receipt_id in ("A", "B"):
        assert "TIME-03" in violations(results[receipt_id])
        assert "MEAL-01" not in violations(results[receipt_id])
    # The third receipt is not part of the split, and the day is still over the cap.
    assert "TIME-03" not in violations(results["C"])
    assert "MEAL-01" in violations(results["C"])


def test_no_split_when_one_member_alone_breaches(policy):
    results = evaluate_batch([meal("80.00", "A", **LUNCH), meal("20.00", "B", **DINNER)], policy)
    for receipt_id in ("A", "B"):
        assert "MEAL-01" in violations(results[receipt_id])
        assert "TIME-03" not in violations(results[receipt_id])


@pytest.mark.parametrize(
    "change",
    [
        {"merchant_name": "Bluebird Cafe"},
        {"transaction_datetime": "2026-04-28T19:40:00"},
        {"employee_id": "E-OTHER"},
    ],
)
def test_no_split_across_merchants_days_or_employees(policy, change):
    results = evaluate_batch(
        [meal("40.00", "A", **LUNCH), meal("40.00", "B", **{**DINNER, **change})], policy
    )
    assert "TIME-03" not in violations(results["A"])
    assert "TIME-03" not in violations(results["B"])


def test_merchant_names_are_matched_ignoring_case_and_spaces(policy):
    second = meal("40.00", "B", **{**DINNER, "merchant_name": " copper skillet "})
    assert "TIME-03" in violations(evaluate_batch([meal("40.00", "A", **LUNCH), second], policy)["A"])


def test_meal_split_uses_the_regional_cap(policy):
    results = evaluate_batch(
        [meal("35.00", "A", entity="APAC", **LUNCH), meal("35.00", "B", entity="APAC", **DINNER)], policy
    )
    assert "TIME-03" in violations(results["A"])
    assert decision(results["A"], "REG-02").outcome == Outcome.NOT_APPLICABLE


def test_doc01_split(policy):
    def charge(receipt_id, when, **overrides):
        fields = {"itemized": False, "submitted_expense_type": "Office Supplies", **when, **overrides}
        return make_case([{"cat": "other", "usd": "50.00"}], receipt_id=receipt_id, **fields)

    results = evaluate_batch([charge("A", LUNCH), charge("B", DINNER)], policy)
    for receipt_id in ("A", "B"):
        assert (time03(results, receipt_id).outcome, time03(results, receipt_id).line_ids) == (
            Outcome.VIOLATED,
            (),
        )
        assert "DOC-01" not in violations(results[receipt_id])
    # Every receipt in the group must be non-itemized for this to be an itemization split.
    mixed = evaluate_batch([charge("A", LUNCH), charge("B", DINNER, itemized=True)], policy)
    assert "TIME-03" not in violations(mixed["A"])


def test_non_itemized_meals_split_both_thresholds_and_report_only_the_split(policy):
    def charge(receipt_id, when):
        return make_case([{"cat": "other", "usd": "50.00"}], receipt_id=receipt_id, itemized=False, **when)

    results = evaluate_batch([charge("A", LUNCH), charge("B", DINNER)], policy)
    assert set(violations(results["A"])) == {"TIME-03"}


def test_gift_split(policy):
    def gift(receipt_id, when, name="A. Moreau"):
        recipient = {"name": name, "type": "client", "quote": f"for {name}"}
        return make_case(
            [{"cat": "gift", "usd": "30.00", "recipient": recipient}],
            receipt_id=receipt_id,
            submitted_expense_type="Client Gifts",
            mcc="5311",
            **when,
        )

    results = evaluate_batch([gift("A", LUNCH), gift("B", DINNER)], policy)
    for receipt_id in ("A", "B"):
        assert "TIME-03" in violations(results[receipt_id])
        assert "GIFT-01" not in violations(results[receipt_id])
    separate = evaluate_batch([gift("A", LUNCH), gift("B", DINNER, name="B. Chen")], policy)
    assert "TIME-03" not in violations(separate["A"])
