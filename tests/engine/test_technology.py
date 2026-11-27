"""TECH-02 to TECH-04 and ENT-01: rules a recorded approval can satisfy (EXC-02)."""

import pytest
from factories import decision, make_case, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate

EQUIPMENT = {"submitted_expense_type": "Computer Equipment", "mcc": "5943"}


@pytest.mark.parametrize(
    "unit, ref, outcome",
    [
        ("200.00", None, "SATISFIED"),
        ("200.01", None, "VIOLATED"),
        ("329.00", "PA-2026-0001", "WAIVED"),
        ("329.00", "MA-2026-0001", "VIOLATED"),
        ("329.00", "ZZ-2026-0001", "VIOLATED"),
    ],
)
def test_tech02_boundary(policy, unit, ref, outcome):
    case = make_case([{"cat": "computer_accessory", "usd": unit}], pre_approval_ref=ref, **EQUIPMENT)
    assert decision(evaluate(case, (), policy), "TECH-02").outcome == outcome


def test_tech02_is_judged_on_unit_price_not_line_total(policy):
    case = make_case([{"cat": "computer_accessory", "usd": "300.00", "qty": 2}], **EQUIPMENT)
    assert decision(evaluate(case, (), policy), "TECH-02").outcome == Outcome.SATISFIED


def test_tech02_cites_only_items_above_the_cap(policy):
    case = make_case(
        [{"cat": "computer_accessory", "usd": "329.00"}, {"cat": "computer_accessory", "usd": "14.99"}],
        **EQUIPMENT,
    )
    tech02 = decision(evaluate(case, (), policy), "TECH-02")
    assert (tech02.outcome, tech02.severity, tech02.line_ids) == (Outcome.VIOLATED, "medium", ("T-001-L1",))


def test_tech02_not_applicable_without_accessories(policy):
    case = make_case([{"cat": "software_subscription", "usd": "10.00"}], pre_approval_ref="MA-1", **EQUIPMENT)
    assert decision(evaluate(case, (), policy), "TECH-02").outcome == Outcome.NOT_APPLICABLE


def test_named_case_rcp_006_and_026(gold_case):
    _, rcp_006 = gold_case("RCP-006")
    assert rcp_006.disposition == "pass"
    _, rcp_026 = gold_case("RCP-026")
    tech02 = decision(rcp_026, "TECH-02")
    assert (tech02.outcome, tech02.severity, tech02.line_ids) == (Outcome.VIOLATED, "medium", ("RCP-026-L1",))
    assert rcp_026.disposition == "flag"


def test_pre_approval_does_not_waive_tech04(policy):
    # RCP-032's shape, with a reference of the wrong kind.
    line = {"cat": "software_subscription", "usd": "144.00"}
    software = {"submitted_expense_type": "Software", "mcc": "5734"}
    wrong_kind = evaluate(make_case([line], pre_approval_ref="PA-2026-0001", **software), (), policy)
    assert decision(wrong_kind, "TECH-04").outcome == Outcome.VIOLATED
    assert decision(wrong_kind, "TECH-04").severity == "low"
    assert wrong_kind.disposition == "review"
    right_kind = evaluate(make_case([line], pre_approval_ref="MA-2026-0001", **software), (), policy)
    assert decision(right_kind, "TECH-04").outcome == Outcome.WAIVED
    assert right_kind.disposition == "pass"


def test_tech03_ent01_need_category_other(policy):
    handset = evaluate(
        make_case([{"cat": "other", "usd": "799.00", "kind": "mobile_handset"}], **EQUIPMENT), (), policy
    )
    assert decision(handset, "TECH-03").outcome == Outcome.VIOLATED
    assert decision(handset, "TECH-03").severity == "high"
    # The hint alone does nothing: the taxonomy category decides first.
    case = make_case(
        [{"cat": "personal_electronics", "usd": "799.00", "kind": "mobile_handset"}], **EQUIPMENT
    )
    not_other = evaluate(case, (), policy)
    assert "TECH-03" not in violations(not_other)
    assert "TECH-01" in violations(not_other)

    venue_line = {"cat": "other", "usd": "240.00", "kind": "entertainment_venue"}
    client = {"submitted_expense_type": "Client Entertainment", "attendee_count": 2}
    venue = evaluate(make_case([venue_line], **client), (), policy)
    assert decision(venue, "ENT-01").outcome == Outcome.VIOLATED
    assert decision(venue, "ENT-01").severity == "medium"
    food = evaluate(make_case([{**venue_line, "cat": "food_beverage"}], **client), (), policy)
    assert "ENT-01" not in violations(food)


@pytest.mark.parametrize(
    "ref, outcome", [("VP-2026-0009", "WAIVED"), ("PA-2026-0009", "VIOLATED"), (None, "VIOLATED")]
)
def test_ent01_needs_a_vp_approval(policy, ref, outcome):
    line = {"cat": "other", "usd": "240.00", "kind": "entertainment_venue"}
    case = make_case(
        [line], submitted_expense_type="Client Entertainment", attendee_count=2, pre_approval_ref=ref
    )
    assert decision(evaluate(case, (), policy), "ENT-01").outcome == outcome
