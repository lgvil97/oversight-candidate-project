"""Step 1 of the engine: everything a rule needs, derived once per receipt.

Rules never read each other's decisions. Whatever decides which rule governs, and which
items a rule may count, is settled here before any rule runs.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from validator.engine.catalogue import Policy
from validator.engine.decision import line_order
from validator.engine.params import Tables
from validator.models import ClassifiedItem, Receipt, Recipient


@dataclass(frozen=True)
class EngineItem:
    """A classified line item with its amounts in USD."""

    line_id: str
    category: str
    confidence: Decimal
    recipient: Recipient | None
    kind: str
    quantity: Decimal
    unit_price_usd: Decimal
    amount_usd: Decimal


@dataclass(frozen=True)
class Case:
    """A receipt with its classified items: the engine's input."""

    receipt: Receipt
    items: tuple[ClassifiedItem, ...]


@dataclass(frozen=True)
class Facts:
    items: tuple[EngineItem, ...]  # items a rule may use, in line order
    uncertain: tuple[EngineItem, ...]  # items below the confidence threshold (EXC-03); used by no other rule
    approval_kind: str | None  # kind of the recorded reference, "unknown", or None when there is none
    entity: str  # APAC, EMEA or GLOBAL, from the employee's country
    mcc_tier: str  # high, medium or low
    tables: Tables


def related_cases(case: Case, all_cases: Sequence[Case]) -> tuple[Case, ...]:
    """Every other case that shares the employee and calendar date, the trip, or the approval
    reference. These are the receipts that can change a decision on this one."""
    receipt = case.receipt
    related = []
    for other in all_cases:
        o = other.receipt
        if o.receipt_id == receipt.receipt_id:
            continue
        same_day = (
            o.employee_id == receipt.employee_id
            and receipt.transaction_datetime is not None
            and o.transaction_datetime is not None
            and o.transaction_datetime.date() == receipt.transaction_datetime.date()
        )
        same_trip = receipt.trip_id is not None and o.trip_id == receipt.trip_id
        same_reference = (
            receipt.pre_approval_ref is not None and o.pre_approval_ref == receipt.pre_approval_ref
        )
        if same_day or same_trip or same_reference:
            related.append(other)
    return tuple(sorted(related, key=lambda c: c.receipt.receipt_id))


def engine_items(case: Case) -> tuple[EngineItem, ...]:
    """Join each classified item with its receipt line, in line order."""
    lines = {line.line_id: line for line in case.receipt.line_items}
    if set(lines) != {item.line_id for item in case.items} or len(case.items) != len(lines):
        raise ValueError(f"{case.receipt.receipt_id}: classified items do not match the receipt's lines")
    receipt = case.receipt
    rate = receipt.fx_rate_to_usd
    if rate is None and receipt.currency == "USD":
        rate = Decimal("1")
    items = []
    for item in case.items:
        line = lines[item.line_id]
        if rate is not None:
            unit_price_usd = line.unit_price * rate
        else:
            # No conversion rate on the receipt (reported under DOC-04): fall back to the line's USD amount.
            unit_price_usd = line.amount_usd / line.quantity if line.quantity else line.amount_usd
        items.append(
            EngineItem(
                line_id=item.line_id,
                category=item.category,
                confidence=item.confidence,
                recipient=item.recipient,
                kind=item.kind,
                quantity=line.quantity,
                unit_price_usd=unit_price_usd,
                amount_usd=line.amount_usd,
            )
        )
    return tuple(sorted(items, key=lambda i: line_order(i.line_id)))


def derive_facts(
    case: Case, related: Sequence[Case], policy: Policy, eur_usd_rate: Decimal | None = None
) -> Facts:
    receipt, params, tables = case.receipt, policy.params, policy.tables
    all_items = engine_items(case)

    # EXC-03: an item below the threshold leaves every other rule's calculation.
    # A non-itemized charge is `other` by definition and is never uncertain.
    def is_uncertain(item: EngineItem) -> bool:
        return receipt.itemized and item.confidence < params.exc03_min_confidence

    return Facts(
        items=tuple(i for i in all_items if not is_uncertain(i)),
        uncertain=tuple(i for i in all_items if is_uncertain(i)),
        approval_kind=_approval_kind(receipt.pre_approval_ref, tables),
        entity=_entity(receipt.employee_country, tables),
        mcc_tier=tables.mcc_risk.get(receipt.mcc, "low"),
        tables=tables,
    )


def _approval_kind(reference: str | None, tables: Tables) -> str | None:
    """EXC-02: a reference waives only the rule that asks for its kind. An unrecognised
    reference is "unknown" and waives nothing."""
    if reference is None:
        return None
    for prefix, kind in tables.approval_prefixes.items():
        if reference.startswith(prefix):
            return kind
    return "unknown"


def _entity(country: str, tables: Tables) -> str:
    for entity, countries in tables.entities.items():
        if country in countries:
            return entity
    return "GLOBAL"
