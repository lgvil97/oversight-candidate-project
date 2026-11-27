"""Named synthetic scenarios for what the 32 receipts never exercise.

Each scenario is a list of cases evaluated together and the rule the first case must raise.
Eleven exception rules never fire in the dataset's answers; each has a scenario here. The
rest cover the cross-receipt sums, which no in-scope receipt exercises.
"""

from decimal import Decimal

from factories import make_case

from validator.engine.facts import Case

_OFFICE = {"submitted_expense_type": "Office Supplies", "mcc": "5943"}
_TRAVEL = {"submitted_expense_type": "Travel - Other", "mcc": "5311", "trip_id": "TRIP-1", "trip_nights": 3}
_EUR = {"currency": "EUR", "fx_rate_to_usd": "1.08"}
_AT_MERCHANT = {"merchant_name": "Copper Skillet"}
_OFFICIAL = {"name": "R. Delgado", "type": "government_official", "quote": "for R. Delgado"}
_COLLEAGUE = {"name": "Dana", "type": "employee", "quote": "for Dana"}


def _meal(usd: str, receipt_id: str = "T-001", **overrides) -> Case:
    return make_case([{"cat": "food_beverage", "usd": usd}], receipt_id=receipt_id, **overrides)


# (name, rule the first case must raise, cases evaluated together)
SCENARIOS: list[tuple[str, str, list[Case]]] = [
    # The eleven exception rules that never fire in the dataset's answers.
    (
        "meal above $150 with no attendee count",
        "MEAL-02",
        [_meal("151.00", submitted_expense_type="Meals - Team")],
    ),
    (
        "venue spend with no VP approval",
        "ENT-01",
        [
            make_case(
                [{"cat": "other", "usd": "240.00", "kind": "entertainment_venue"}],
                submitted_expense_type="Client Entertainment",
                attendee_count=2,
            )
        ],
    ),
    ("gambling", "ENT-02", [make_case([{"cat": "gambling", "usd": "50.00"}], **_OFFICE)]),
    (
        "gift to an employee",
        "GIFT-03",
        [make_case([{"cat": "gift", "usd": "25.00", "recipient": _COLLEAGUE}], **_OFFICE)],
    ),
    (
        "OTC medication with no trip",
        "HEALTH-01",
        [make_case([{"cat": "health_otc", "usd": "5.00"}], **_OFFICE)],
    ),
    (
        "prescription medication",
        "HEALTH-01",
        [make_case([{"cat": "other", "usd": "30.00", "kind": "prescription_medication"}], **_TRAVEL)],
    ),
    (
        "mobile handset",
        "TECH-03",
        [make_case([{"cat": "other", "usd": "799.00", "kind": "mobile_handset"}], **_OFFICE)],
    ),
    (
        "no merchant name",
        "DOC-02",
        [make_case([{"cat": "office_supplies", "usd": "12.00"}], merchant_name=None, **_OFFICE)],
    ),
    (
        "foreign currency with no rate",
        "DOC-04",
        [
            make_case(
                [{"cat": "office_supplies", "usd": "12.00"}], currency="EUR", fx_rate_to_usd=None, **_OFFICE
            )
        ],
    ),
    ("APAC meal above the regional cap", "REG-02", [_meal("60.01", entity="APAC")]),
    (
        "EMEA meal above the regional cap",
        "REG-03",
        [_meal(str(Decimal("70.01") * Decimal("1.08")), entity="EMEA", total_amount=Decimal("10"), **_EUR)],
    ),
    (
        "EMEA receipt above the VAT threshold",
        "REG-04",
        [
            make_case(
                [{"cat": "office_supplies", "usd": "54.01"}],
                entity="EMEA",
                total_amount=Decimal("50.01"),
                **_EUR,
                **_OFFICE,
            )
        ],
    ),
    # Sums that span receipts.
    (
        "a day's meals at two merchants",
        "MEAL-01",
        [
            _meal("40.00", "A"),
            _meal("40.00", "B", merchant_name="Bistro Two", transaction_datetime="2026-04-14T19:00:00"),
        ],
    ),
    (
        "OTC medication across a trip",
        "HEALTH-01",
        [
            make_case([{"cat": "health_otc", "usd": "15.00"}], receipt_id="A", **_TRAVEL),
            make_case(
                [{"cat": "health_otc", "usd": "15.00"}],
                receipt_id="B",
                transaction_datetime="2026-04-16T09:00:00",
                **_TRAVEL,
            ),
        ],
    ),
    (
        "one baggage allowance across two receipts",
        "PERS-02",
        [
            make_case(
                [{"cat": "clothing", "usd": "100.00"}], receipt_id="A", pre_approval_ref="BD-7", **_TRAVEL
            ),
            make_case(
                [{"cat": "clothing", "usd": "100.00"}],
                receipt_id="B",
                pre_approval_ref="BD-7",
                employee_id="E-2",
                **_TRAVEL,
            ),
        ],
    ),
    (
        "meal split with a third receipt elsewhere",
        "TIME-03",
        [
            _meal("40.00", "A", **_AT_MERCHANT),
            _meal("40.00", "B", transaction_datetime="2026-04-14T19:00:00", **_AT_MERCHANT),
            _meal("20.00", "C", merchant_name="Bluebird Cafe", transaction_datetime="2026-04-14T15:00:00"),
        ],
    ),
    (
        "official's lunch and gift, with a gratuity",
        "GIFT-04",
        [
            make_case(
                [
                    {"cat": "food_beverage", "usd": "68.00", "recipient": _OFFICIAL},
                    {"cat": "gift", "usd": "45.00", "recipient": _OFFICIAL},
                    {"cat": "service_fee", "usd": "12.00"},
                ],
                submitted_expense_type="Client Entertainment",
                attendee_count=2,
            )
        ],
    ),
    (
        "uncertain item beside a banned one",
        "PERS-03",
        [
            make_case(
                [{"cat": "tobacco", "usd": "9.00"}, {"cat": "alcohol", "usd": "9.00", "conf": "0.2"}],
                **_OFFICE,
            )
        ],
    ),
]

NEVER_IN_THE_ANSWERS = {
    "MEAL-02", "ENT-01", "ENT-02", "GIFT-03", "HEALTH-01", "TECH-03",
    "DOC-02", "DOC-04", "REG-02", "REG-03", "REG-04",
}  # fmt: skip
