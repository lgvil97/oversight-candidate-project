"""Engine core: one decision per rule, the structural invariants, category bans,
merchant rules and uncertainty."""

from decimal import Decimal

import pytest
from factories import decision, make_case, signal_ids, violations

from validator.engine import engine as engine_module
from validator.engine import registry
from validator.engine.catalogue import PolicyError
from validator.engine.decision import Outcome, violated
from validator.engine.engine import EngineInvariantError, evaluate, evaluate_batch
from validator.engine.facts import derive_facts, related_cases
from validator.engine.registry import implementations

# Declared as Office Supplies so that no meal or travel rule is in play.
OFFICE = {"submitted_expense_type": "Office Supplies", "mcc": "5943"}
PAPER = {"cat": "office_supplies", "usd": "12.00"}


def test_category_ban_cites_every_line(policy):
    case = make_case([{"cat": "tobacco", "usd": "9.00"}, PAPER, {"cat": "tobacco", "usd": "14.00"}], **OFFICE)
    result = evaluate(case, (), policy)
    pers03 = decision(result, "PERS-03")
    assert pers03.outcome == Outcome.VIOLATED
    assert pers03.severity == "high"
    assert pers03.line_ids == ("T-001-L1", "T-001-L3")
    assert result.disposition == "flag"


@pytest.mark.parametrize(
    "rule, cat, sev",
    [
        ("TECH-01", "personal_electronics", "high"),
        ("PERS-03", "tobacco", "high"),
        ("HOUSE-01", "household_goods", "medium"),
        ("GIFT-02", "gift_card", "high"),
        ("ENT-02", "gambling", "high"),
    ],
)
def test_bans(policy, rule, cat, sev):
    result = evaluate(make_case([PAPER, {"cat": cat, "usd": "20.00"}], **OFFICE), (), policy)
    assert decision(result, rule).outcome == Outcome.VIOLATED
    assert decision(result, rule).severity == sev
    assert decision(result, rule).line_ids == ("T-001-L2",)
    clean = evaluate(make_case([PAPER], **OFFICE), (), policy)
    assert decision(clean, rule).outcome == Outcome.NOT_APPLICABLE


def test_mcc_high_raises_exception_with_no_lines(policy):
    result = evaluate(make_case([PAPER], **{**OFFICE, "mcc": "5921"}), (), policy)
    mcc01 = decision(result, "MCC-01")
    assert (mcc01.outcome, mcc01.severity, mcc01.line_ids) == (Outcome.VIOLATED, "high", ())
    assert "MCC-02" not in signal_ids(result)


def test_mcc_medium_is_signal_only(policy):
    result = evaluate(make_case([PAPER], **{**OFFICE, "mcc": "5912"}), (), policy)
    assert signal_ids(result) == {"MCC-02"}
    assert not violations(result)
    assert result.disposition == "review"


def test_unlisted_mcc_is_low(policy):
    result = evaluate(make_case([PAPER], **{**OFFICE, "mcc": "9999"}), (), policy)
    assert "MCC-01" not in violations(result)
    assert "MCC-02" not in signal_ids(result)


def test_uncertain_item_is_excluded_and_signalled(policy):
    result = evaluate(make_case([{"cat": "tobacco", "usd": "9.00", "conf": "0.3"}], **OFFICE), (), policy)
    assert decision(result, "EXC-03").outcome == Outcome.SIGNAL
    assert "T-001-L1" in decision(result, "EXC-03").because
    assert "PERS-03" not in violations(result)
    assert result.disposition == "review"


@pytest.mark.parametrize("confidence, uncertain", [("0.49", True), ("0.50", False), ("0.51", False)])
def test_uncertainty_threshold_is_below_not_at(policy, confidence, uncertain):
    result = evaluate(
        make_case([{"cat": "tobacco", "usd": "9.00", "conf": confidence}], **OFFICE), (), policy
    )
    assert ("EXC-03" in signal_ids(result)) == uncertain
    assert ("PERS-03" in violations(result)) == (not uncertain)


def test_non_itemized_line_is_never_uncertain(policy):
    case = make_case([{"cat": "other", "usd": "40.00", "conf": "0"}], itemized=False, **OFFICE)
    assert "EXC-03" not in signal_ids(evaluate(case, (), policy))


def test_one_decision_per_rule(policy):
    result = evaluate(make_case([PAPER], **OFFICE), (), policy)
    rule_ids = [d.rule_id for d in result.decisions]
    assert rule_ids == sorted(set(rule_ids))
    assert set(rule_ids) == set(implementations(policy))
    assert result.policy_version == policy.version


def test_evaluate_runs_only_the_selected_rules(policy):
    result = evaluate(make_case([PAPER], **{**OFFICE, "mcc": "5921"}), (), policy, rule_ids={"MCC-01"})
    assert [d.rule_id for d in result.decisions] == ["MCC-01"]
    assert result.disposition == "flag"


def _only_rule(monkeypatch, rule_id, fn):
    """Make the engine run one stand-in rule, to check what it refuses to accept from a rule."""
    monkeypatch.setattr(engine_module, "implementations", lambda policy: {rule_id: fn})


def test_engine_rejects_line_ids_on_receipt_scope_rule(policy, monkeypatch):
    _only_rule(monkeypatch, "MCC-01", lambda receipt, facts, p: violated(facts.items, "fake"))
    with pytest.raises(EngineInvariantError, match="MCC-01"):
        evaluate(make_case([PAPER], **OFFICE), (), policy)


def test_engine_rejects_line_scope_violation_that_cites_nothing(policy, monkeypatch):
    _only_rule(monkeypatch, "PERS-03", lambda receipt, facts, p: violated((), "fake"))
    with pytest.raises(EngineInvariantError, match="PERS-03"):
        evaluate(make_case([PAPER], **OFFICE), (), policy)


def test_engine_rejects_a_cited_service_fee(policy, monkeypatch):
    _only_rule(monkeypatch, "PERS-03", lambda receipt, facts, p: violated(facts.items, "fake"))
    with pytest.raises(EngineInvariantError, match="service fee"):
        evaluate(make_case([{"cat": "service_fee", "usd": "3.00"}], **OFFICE), (), policy)


def test_engine_rejects_a_cited_uncertain_item(policy, monkeypatch):
    _only_rule(monkeypatch, "PERS-03", lambda receipt, facts, p: violated(facts.uncertain, "fake"))
    with pytest.raises(EngineInvariantError, match="uncertain"):
        evaluate(make_case([{"cat": "tobacco", "usd": "3.00", "conf": "0.1"}], **OFFICE), (), policy)


def test_engine_rejects_an_exception_from_a_signal_rule(policy, monkeypatch):
    _only_rule(monkeypatch, "MCC-02", lambda receipt, facts, p: violated((), "fake"))
    with pytest.raises(EngineInvariantError, match="MCC-02"):
        evaluate(make_case([PAPER], **OFFICE), (), policy)


def test_itemized_receipt_with_no_items_does_not_crash(policy):
    result = evaluate(make_case([], **OFFICE), (), policy)
    assert not violations(result)
    assert result.disposition == "pass"


def test_every_rule_has_one_implementation(policy):
    implemented = set(implementations(policy))
    raising = {r for r, spec in policy.rules.items() if spec.kind in ("exception", "signal")}
    assert len(raising) == 36
    assert implemented == raising


def test_a_rule_with_no_implementation_stops_the_engine(policy, monkeypatch):
    monkeypatch.delitem(registry._REGISTRY, "TIME-03")
    with pytest.raises(PolicyError, match="TIME-03"):
        implementations(policy)


def test_named_case_rcp_028(gold_case):
    _, result = gold_case("RCP-028")
    assert result.disposition == "review"
    assert signal_ids(result) == {"MCC-02"}
    assert not violations(result)


def test_entity_is_derived_from_the_employee_country(receipts, gold_cases, policy):
    for case in gold_cases:
        assert derive_facts(case, (), policy).entity == case.receipt.entity


@pytest.mark.parametrize(
    "reference, kind",
    [("PA-2026-0412", "pre_approval"), ("BD-77", "baggage_delay"), ("ZZ-1", "unknown"), (None, None)],
)
def test_approval_kind_is_read_from_the_prefix(policy, reference, kind):
    case = make_case([PAPER], pre_approval_ref=reference, **OFFICE)
    assert derive_facts(case, (), policy).approval_kind == kind


def test_unit_price_is_converted_to_usd(policy):
    case = make_case(
        [{"cat": "computer_accessory", "usd": "216.00", "qty": 2}],
        currency="EUR",
        fx_rate_to_usd="1.08",
        **OFFICE,
    )
    (item,) = derive_facts(case, (), policy).items
    assert item.unit_price_usd == Decimal("108.00")
    assert item.amount_usd == Decimal("216.00")


def test_related_cases_share_employee_and_date_or_trip_or_reference():
    base = make_case([PAPER], receipt_id="A", trip_id="TRIP-1", pre_approval_ref="PA-1")
    same_day = make_case([PAPER], receipt_id="B")
    same_trip = make_case(
        [PAPER], receipt_id="C", transaction_datetime="2026-04-20T09:00:00", trip_id="TRIP-1"
    )
    same_ref = make_case(
        [PAPER],
        receipt_id="D",
        employee_id="E-OTHER",
        transaction_datetime="2026-05-01T09:00:00",
        pre_approval_ref="PA-1",
    )
    unrelated = make_case([PAPER], receipt_id="E", employee_id="E-OTHER")
    related = related_cases(base, [base, same_day, same_trip, same_ref, unrelated])
    assert [c.receipt.receipt_id for c in related] == ["B", "C", "D"]


def test_batch_rejects_duplicate_receipt_ids(policy):
    with pytest.raises(ValueError, match="T-001"):
        evaluate_batch([make_case([PAPER]), make_case([PAPER])], policy)
