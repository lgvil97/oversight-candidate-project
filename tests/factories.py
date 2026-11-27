"""Builders for engine tests: synthetic cases, the cases built from the correct answers,
and small helpers for reading an engine result."""

from decimal import Decimal

from evaluation.gold import Gold
from validator.engine.decision import Decision, Outcome
from validator.engine.engine import EngineResult
from validator.engine.facts import Case
from validator.models import ClassifiedItem, LineItem, Receipt, Recipient

_COUNTRY_FOR_ENTITY = {"GLOBAL": "US", "APAC": "IN", "EMEA": "DE"}
_ENTITY_FOR_COUNTRY = {
    "IN": "APAC", "JP": "APAC", "SG": "APAC",
    "GB": "EMEA", "DE": "EMEA", "FR": "EMEA", "NL": "EMEA", "IE": "EMEA", "PT": "EMEA", "ES": "EMEA",
}  # fmt: skip
_RESTRICTED = {
    "alcohol", "tobacco", "personal_electronics", "gift", "gift_card", "household_goods",
    "personal_care", "clothing", "gambling", "jewelry",
}  # fmt: skip


def make_case(lines: list[dict], **receipt_overrides) -> Case:
    """Build a synthetic case.

    Each line is a dict: ``cat`` and ``usd`` are required; ``qty`` (1), ``unit`` (USD unit
    price; default ``usd / qty``), ``conf`` ("1.0"), ``recipient`` (None) and ``kind`` ("none")
    are optional. Receipt defaults: a GLOBAL employee in the US paying in USD, declared as
    Meals - Individual at MCC 5812, itemized, no trip, no attendee count, no approval.
    """
    fields = dict(receipt_overrides)
    receipt_id = fields.pop("receipt_id", "T-001")
    entity = fields.pop("entity", None)
    country = fields.pop("employee_country", None) or _COUNTRY_FOR_ENTITY[entity or "GLOBAL"]
    entity = entity or _ENTITY_FOR_COUNTRY.get(country, "GLOBAL")
    fx = fields.pop("fx_rate_to_usd", Decimal("1"))
    fx = Decimal(fx) if fx is not None else None
    to_local = (lambda usd: usd / fx) if fx else (lambda usd: usd)

    line_items, classified = [], []
    for number, line in enumerate(lines, start=1):
        line_id = f"{receipt_id}-L{number}"
        usd, qty = Decimal(line["usd"]), Decimal(line.get("qty", 1))
        unit_usd = Decimal(line["unit"]) if line.get("unit") is not None else usd / qty
        line_items.append(
            LineItem(
                line_id=line_id,
                description_raw=line.get("text", f"{line['cat']} item"),
                language="en",
                quantity=qty,
                unit_price=to_local(unit_usd),
                amount=to_local(usd),
                amount_usd=usd,
            )
        )
        recipient = line.get("recipient")
        classified.append(
            ClassifiedItem(
                line_id=line_id,
                category=line["cat"],
                restricted=line["cat"] in _RESTRICTED,
                confidence=Decimal(line.get("conf", "1.0")),
                description_en=line.get("text", f"{line['cat']} item"),
                recipient=Recipient(**recipient) if isinstance(recipient, dict) else recipient,
                kind=line.get("kind", "none"),
            )
        )

    total_usd = sum((item.amount_usd for item in line_items), Decimal("0"))
    receipt = Receipt(
        **{
            "receipt_id": receipt_id,
            "employee_id": "E-TEST",
            "employee_country": country,
            "entity": entity,
            "submitted_expense_type": "Meals - Individual",
            "merchant_name": "Test Merchant",
            "mcc": "5812",
            "mcc_description": "Eating places and restaurants",
            "transaction_datetime": "2026-04-14T12:30:00",
            "currency": "USD",
            "fx_rate_to_usd": fx,
            "total_amount": to_local(total_usd),
            "total_amount_usd": total_usd,
            "attendee_count": None,
            "trip_id": None,
            "trip_nights": None,
            "pre_approval_ref": None,
            "itemized": True,
            "line_items": tuple(line_items),
            **fields,
        }
    )
    return Case(receipt=receipt, items=tuple(classified))


def gold_cases(receipts: list[Receipt], gold: dict[str, Gold], recipients: dict[str, dict]) -> list[Case]:
    """Every receipt with the correct categories at confidence 1, as a perfect classifier
    would return them. ``recipients`` maps a line ID to the recipient read from its text."""
    cases = []
    for receipt in receipts:
        answer = gold[receipt.receipt_id]
        items = tuple(
            ClassifiedItem(
                line_id=line.line_id,
                category=answer.categories[line.line_id],
                restricted=answer.restricted[line.line_id],
                confidence=Decimal("1"),
                description_en=line.description_raw,
                recipient=Recipient(**recipients[line.line_id]) if line.line_id in recipients else None,
            )
            for line in receipt.line_items
        )
        cases.append(Case(receipt=receipt, items=items))
    return cases


def decision(result: EngineResult, rule_id: str) -> Decision:
    return next(d for d in result.decisions if d.rule_id == rule_id)


def violations(result: EngineResult) -> dict[str, Decision]:
    return {d.rule_id: d for d in result.decisions if d.outcome == Outcome.VIOLATED}


def signal_ids(result: EngineResult) -> set[str]:
    return {d.rule_id for d in result.decisions if d.outcome == Outcome.SIGNAL}
