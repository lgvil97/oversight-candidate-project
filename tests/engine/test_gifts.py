"""Gift rules: which lines are gifts, who they are for, and which rule tests each line."""

import pytest
from factories import decision, make_case, violations

from validator.engine.decision import Outcome
from validator.engine.engine import evaluate
from validator.engine.facts import derive_facts

GIFTS = {"submitted_expense_type": "Client Gifts", "mcc": "5311"}
ENTERTAINMENT = {"submitted_expense_type": "Client Entertainment", "attendee_count": 2}


def to(name, type="client"):
    return {"name": name, "type": type, "quote": f"for {name}"}


def gift(usd, recipient=None, cat="gift"):
    return {"cat": cat, "usd": usd, "recipient": recipient}


def test_recipient_fixture_quotes_are_in_the_line_text(receipts):
    # The fixture is read by hand from the line text; each quote must really be there.
    import json
    from pathlib import Path

    fixture = json.loads((Path(__file__).parent.parent / "fixtures" / "recipients.json").read_text())
    lines = {line.line_id: line.description_raw for r in receipts for line in r.line_items}
    assert set(fixture) == {"RCP-018-L1", "RCP-022-L1", "RCP-022-L2"}
    for line_id, recipient in fixture.items():
        assert recipient["quote"] in lines[line_id]


def test_gold_rcp_013(gold_case):
    _, result = gold_case("RCP-013")
    assert decision(result, "GIFT-02").line_ids == ("RCP-013-L1",)
    assert "GIFT-01" not in violations(result)


def test_gold_rcp_018(gold_case):
    _, result = gold_case("RCP-018")
    gift01 = decision(result, "GIFT-01")
    assert (gift01.outcome, gift01.severity, gift01.line_ids) == (Outcome.VIOLATED, "medium", ("RCP-018-L1",))
    assert "MCC-01" in violations(result)


def test_gold_rcp_022(gold_case):
    _, result = gold_case("RCP-022")
    gift04 = decision(result, "GIFT-04")
    assert gift04.outcome == Outcome.VIOLATED
    assert gift04.severity == "critical"
    assert gift04.line_ids == ("RCP-022-L1", "RCP-022-L2")
    assert "GIFT-01" not in violations(result)
    assert "MEAL-01" not in violations(result)
    assert result.disposition == "flag"


@pytest.mark.parametrize(
    "amounts, violated", [(["50.00"], False), (["50.01"], True), (["30.00", "20.01"], True)]
)
def test_gift01_cap_per_recipient(policy, amounts, violated):
    case = make_case([gift(usd, to("A. Moreau")) for usd in amounts] + [gift("5.00")], **GIFTS)
    result = evaluate(case, (), policy)
    assert ("GIFT-01" in violations(result)) == violated
    if violated:
        # Every line for that recipient is cited, and the small unnamed card is not.
        assert decision(result, "GIFT-01").line_ids == tuple(
            f"T-001-L{n}" for n in range(1, len(amounts) + 1)
        )
        assert decision(result, "GIFT-01").severity == "medium"


def test_two_recipients_are_capped_separately(policy):
    case = make_case([gift("40.00", to("A. Moreau")), gift("40.00", to("B. Chen"))], **GIFTS)
    assert decision(evaluate(case, (), policy), "GIFT-01").outcome == Outcome.SATISFIED


def test_recipient_names_are_matched_ignoring_case_and_spaces(policy):
    case = make_case([gift("30.00", to("A. Moreau")), gift("30.00", to(" a. moreau "))], **GIFTS)
    assert decision(evaluate(case, (), policy), "GIFT-01").line_ids == ("T-001-L1", "T-001-L2")


@pytest.mark.parametrize("amount, violated", [("9.99", False), ("10.00", True)])
def test_unnamed_gift_threshold(policy, amount, violated):
    result = evaluate(make_case([gift(amount)], **GIFTS), (), policy)
    assert ("GIFT-01" in violations(result)) == violated


def test_unnamed_gifts_are_each_tested_on_their_own(policy):
    # Three unnamed $9 gifts total $27, but no single line reaches $10.
    case = make_case([gift("9.00"), gift("9.00"), gift("9.00")], **GIFTS)
    assert "GIFT-01" not in violations(evaluate(case, (), policy))


def test_both_parts_of_gift01_make_one_exception(policy):
    case = make_case([gift("60.00", to("A. Moreau")), gift("12.00"), gift("20.00", to("B. Chen"))], **GIFTS)
    assert decision(evaluate(case, (), policy), "GIFT-01").line_ids == ("T-001-L1", "T-001-L2")


def test_gift_card_left_out_of_cap_sum(policy):
    recipient = to("A. Moreau")
    case = make_case([gift("100.00", recipient, cat="gift_card"), gift("40.00", recipient)], **GIFTS)
    result = evaluate(case, (), policy)
    assert "GIFT-01" not in violations(result)
    assert decision(result, "GIFT-02").line_ids == ("T-001-L1",)


def test_only_gift_cards_means_gift01_has_nothing_to_test(policy):
    result = evaluate(make_case([gift("100.00", cat="gift_card")], **GIFTS), (), policy)
    assert decision(result, "GIFT-01").outcome == Outcome.NOT_APPLICABLE


def test_gratuity_never_cited_for_official(policy):
    official = to("R. Delgado", "government_official")
    lines = [
        {"cat": "food_beverage", "usd": "68.00", "recipient": official},
        {"cat": "service_fee", "usd": "12.00", "recipient": official},
    ]
    result = evaluate(make_case(lines, **ENTERTAINMENT), (), policy)
    assert decision(result, "GIFT-04").line_ids == ("T-001-L1",)


def test_official_lines_leave_gift01(policy):
    official = to("R. Delgado", "government_official")
    case = make_case([gift("200.00", official), gift("60.00", to("A. Moreau"))], **GIFTS)
    result = evaluate(case, (), policy)
    assert decision(result, "GIFT-04").line_ids == ("T-001-L1",)
    assert decision(result, "GIFT-01").line_ids == ("T-001-L2",)


def test_gift04_at_any_amount_and_any_declared_type(policy):
    official = to("R. Delgado", "government_official")
    case = make_case(
        [{"cat": "office_supplies", "usd": "2.00", "recipient": official}],
        submitted_expense_type="Office Supplies",
    )
    result = evaluate(case, (), policy)
    assert decision(result, "GIFT-04").severity == "critical"
    assert result.disposition == "flag"


def test_food_at_meal_with_client_guest_is_not_a_gift(policy):
    lines = [{"cat": "food_beverage", "usd": "80.00", "recipient": to("A. Moreau")}]
    result = evaluate(make_case(lines, **ENTERTAINMENT), (), policy)
    assert decision(result, "GIFT-01").outcome == Outcome.NOT_APPLICABLE


def test_a_gift_item_on_a_meal_receipt_is_still_a_gift(policy):
    lines = [{"cat": "food_beverage", "usd": "80.00"}, gift("60.00", to("A. Moreau"))]
    result = evaluate(make_case(lines, **ENTERTAINMENT), (), policy)
    assert decision(result, "GIFT-01").line_ids == ("T-001-L2",)


def test_gift_category_alone_is_not_a_gift_under_gift01(policy):
    # The policy's test is the declared type or a named recipient, not the item category.
    case = make_case([gift("30.00")], submitted_expense_type="Office Supplies", mcc="5943")
    assert decision(evaluate(case, (), policy), "GIFT-01").outcome == Outcome.NOT_APPLICABLE


def test_recipient_of_unclear_type_is_treated_as_a_client(policy):
    case = make_case([gift("50.01", to("J. Park", "unclear"))], submitted_expense_type="Office Supplies")
    assert "GIFT-01" in violations(evaluate(case, (), policy))


def test_employee_gift(policy):
    case = make_case(
        [gift("25.00", to("Dana, QA team", "employee"))], submitted_expense_type="Office Supplies"
    )
    result = evaluate(case, (), policy)
    gift03 = decision(result, "GIFT-03")
    assert (gift03.outcome, gift03.severity, gift03.line_ids) == (Outcome.VIOLATED, "medium", ("T-001-L1",))
    assert "GIFT-01" not in violations(result)


def test_uncertain_gift_line_is_left_out(policy):
    case = make_case([{**gift("200.00", to("R. Delgado", "government_official")), "conf": "0.2"}], **GIFTS)
    result = evaluate(case, (), policy)
    assert not {"GIFT-01", "GIFT-04"} & set(violations(result))


def test_partition_puts_each_line_in_one_place(policy):
    official = to("R. Delgado", "government_official")
    lines = [
        gift("20.00", official),  # L1 official
        gift("25.00", to("A. Moreau"), cat="gift_card"),  # L2 gift card
        gift("15.00", to("Dana", "employee")),  # L3 employee
        gift("30.00", to("A. Moreau")),  # L4 named client
        gift("8.00"),  # L5 unnamed
        {"cat": "service_fee", "usd": "3.00"},  # L6 not a gift
    ]
    facts = derive_facts(make_case(lines, **GIFTS), (), policy)
    ids = lambda items: [i.line_id[-2:] for i in items]  # noqa: E731
    assert ids(facts.official_lines) == ["L1"]
    assert ids(facts.gifts.gift_cards) == ["L2"]
    assert ids(facts.gifts.employee) == ["L3"]
    assert {name: ids(items) for name, items in facts.gifts.by_recipient.items()} == {"a. moreau": ["L4"]}
    assert ids(facts.gifts.unnamed) == ["L5"]
