"""PERS-01, PERS-02, LAUNDRY-01 and HEALTH-01 (non-reimbursable-items.md)."""

import pytest
from factories import decision, make_case, signal_ids, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate, evaluate_batch

TRAVEL = {"submitted_expense_type": "Travel - Other", "mcc": "5311", "trip_id": "TRIP-1", "trip_nights": 3}
SHIRT = {"cat": "clothing", "usd": "100.00"}
TOOTHBRUSH = {"cat": "personal_care", "usd": "50.00", "kind": "essential_toiletry"}
PRESCRIPTION = {"cat": "other", "usd": "30.00", "kind": "prescription_medication"}


def test_named_case_rcp_027(gold_case):
    _, result = gold_case("RCP-027")
    pers02 = decision(result, "PERS-02")
    assert pers02.outcome == Outcome.VIOLATED
    assert pers02.line_ids == ("RCP-027-L1", "RCP-027-L2")
    assert signal_ids(result) == {"MCC-02"}
    assert result.disposition == "flag"


def test_named_case_rcp_031(gold_case):
    _, result = gold_case("RCP-031")
    laundry = decision(result, "LAUNDRY-01")
    assert (laundry.outcome, laundry.severity, laundry.line_ids) == (Outcome.VIOLATED, "low", ("RCP-031-L1",))
    assert result.disposition == "review"


@pytest.mark.parametrize("nights, violated", [(None, True), (3, True), (4, False), (5, False)])
def test_laundry_boundary(policy, nights, violated):
    trip = {"trip_id": "TRIP-1" if nights is not None else None, "trip_nights": nights}
    case = make_case([{"cat": "laundry_service", "usd": "34.00"}], **{**TRAVEL, "mcc": "7216", **trip})
    assert ("LAUNDRY-01" in violations(evaluate(case, (), policy))) == violated


def test_laundry_on_a_trip_of_unknown_length_cannot_be_decided(policy):
    case = make_case([{"cat": "laundry_service", "usd": "34.00"}], **{**TRAVEL, "trip_nights": None})
    assert decision(evaluate(case, (), policy), "LAUNDRY-01").outcome == Outcome.UNDETERMINED


def test_clothing_without_a_baggage_reference(policy):
    for reference in (None, "PA-2026-0001"):
        result = evaluate(make_case([SHIRT], pre_approval_ref=reference, **TRAVEL), (), policy)
        assert decision(result, "PERS-02").outcome == Outcome.VIOLATED


@pytest.mark.parametrize("toiletry_usd, outcome", [("50.00", "WAIVED"), ("50.01", "VIOLATED")])
def test_baggage_allowance_shared(policy, toiletry_usd, outcome):
    case = make_case([SHIRT, {**TOOTHBRUSH, "usd": toiletry_usd}], pre_approval_ref="BD-2026-0007", **TRAVEL)
    result = evaluate(case, (), policy)
    assert decision(result, "PERS-02").outcome == outcome
    assert decision(result, "PERS-01").outcome == outcome
    if outcome == "VIOLATED":
        assert decision(result, "PERS-02").line_ids == ("T-001-L1",)
        assert decision(result, "PERS-01").line_ids == ("T-001-L2",)


def test_baggage_allowance_spans_receipts(policy):
    first = make_case([SHIRT], receipt_id="A", pre_approval_ref="BD-2026-0007", **TRAVEL)
    second = make_case([SHIRT], receipt_id="B", pre_approval_ref="BD-2026-0007", employee_id="E-2", **TRAVEL)
    results = evaluate_batch([first, second], policy)
    assert decision(results["A"], "PERS-02").outcome == Outcome.VIOLATED
    assert decision(results["B"], "PERS-02").outcome == Outcome.VIOLATED
    assert decision(evaluate(first, (), policy), "PERS-02").outcome == Outcome.WAIVED


def test_massage_never_covered_by_baggage(policy):
    case = make_case([{"cat": "personal_care", "usd": "60.00"}], pre_approval_ref="BD-2026-0007", **TRAVEL)
    assert decision(evaluate(case, (), policy), "PERS-01").outcome == Outcome.VIOLATED


def test_pers01_cites_non_essential_lines_even_when_toiletries_are_covered(policy):
    case = make_case(
        [TOOTHBRUSH, {"cat": "personal_care", "usd": "60.00"}], pre_approval_ref="BD-1", **TRAVEL
    )
    pers01 = decision(evaluate(case, (), policy), "PERS-01")
    assert (pers01.outcome, pers01.line_ids) == (Outcome.VIOLATED, ("T-001-L2",))


def test_essential_toiletry_without_a_baggage_reference_is_personal_care(policy):
    assert "PERS-01" in violations(evaluate(make_case([TOOTHBRUSH], **TRAVEL), (), policy))


@pytest.mark.parametrize(
    "trip, amounts, violated",
    [
        ("T1", ["25.00"], False),
        ("T1", ["25.01"], True),
        ("T1", ["15.00", "10.01"], True),
        (None, ["5.00"], True),
    ],
)
def test_health01_boundary(policy, trip, amounts, violated):
    lines = [{"cat": "health_otc", "usd": usd} for usd in amounts]
    case = make_case(lines, **{**TRAVEL, "mcc": "5912", "trip_id": trip, "trip_nights": 3 if trip else None})
    result = evaluate(case, (), policy)
    assert ("HEALTH-01" in violations(result)) == violated
    if violated:
        assert decision(result, "HEALTH-01").severity == "low"
        assert len(decision(result, "HEALTH-01").line_ids) == len(amounts)


def test_health01_trip_total_spans_receipts(policy):
    otc = {"cat": "health_otc", "usd": "15.00"}
    first = make_case([otc], receipt_id="A", **{**TRAVEL, "mcc": "5912"})
    second = make_case(
        [otc], receipt_id="B", transaction_datetime="2026-04-16T09:00:00", **{**TRAVEL, "mcc": "5912"}
    )
    results = evaluate_batch([first, second], policy)
    assert decision(results["A"], "HEALTH-01").line_ids == ("A-L1",)
    assert decision(results["B"], "HEALTH-01").line_ids == ("B-L1",)
    assert "HEALTH-01" not in violations(evaluate(first, (), policy))


def test_health01_prescription_cites_only_breaching_lines(policy):
    case = make_case([PRESCRIPTION, {"cat": "health_otc", "usd": "8.99"}], **{**TRAVEL, "mcc": "5912"})
    health = decision(evaluate(case, (), policy), "HEALTH-01")
    assert (health.outcome, health.severity, health.line_ids) == (Outcome.VIOLATED, "medium", ("T-001-L1",))


def test_health01_prescription_and_otc_both_in_breach(policy):
    case = make_case([PRESCRIPTION, {"cat": "health_otc", "usd": "25.01"}], **{**TRAVEL, "mcc": "5912"})
    health = decision(evaluate(case, (), policy), "HEALTH-01")
    assert (health.severity, health.line_ids) == ("medium", ("T-001-L1", "T-001-L2"))


def test_health01_prescription_hint_needs_category_other(policy):
    case = make_case(
        [{"cat": "health_otc", "usd": "8.99", "kind": "prescription_medication"}], **{**TRAVEL, "mcc": "5912"}
    )
    assert "HEALTH-01" not in violations(evaluate(case, (), policy))
