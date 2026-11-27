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
class Baggage:
    """The baggage-delay allowance (PERS-01, PERS-02): one allowance per delay, shared between
    essential toiletries and clothing, across every receipt that records the same reference."""

    eligible: tuple[EngineItem, ...]  # the lines on this receipt the allowance can cover
    total_usd: Decimal  # eligible spend across all receipts sharing the reference


@dataclass(frozen=True)
class Facts:
    items: tuple[EngineItem, ...]  # items a rule may use, in line order
    uncertain: tuple[EngineItem, ...]  # items below the confidence threshold (EXC-03); used by no other rule
    approval_kind: str | None  # kind of the recorded reference, "unknown", or None when there is none
    entity: str  # APAC, EMEA or GLOBAL, from the employee's country
    mcc_tier: str  # high, medium or low
    tables: Tables
    baggage: "Baggage | None"  # set when a baggage-delay reference is recorded
    otc_trip_total_usd: Decimal | None  # OTC medication across the trip's receipts; None with no trip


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


def usable_items(case: Case, policy: Policy) -> tuple[tuple[EngineItem, ...], tuple[EngineItem, ...]]:
    """Split a case's items into those a rule may use and the uncertain ones (EXC-03).

    An item below the confidence threshold leaves every other rule's calculation. A
    non-itemized charge is `other` by definition and is never uncertain.
    """
    threshold = policy.params.exc03_min_confidence
    usable, uncertain = [], []
    for item in engine_items(case):
        if case.receipt.itemized and item.confidence < threshold:
            uncertain.append(item)
        else:
            usable.append(item)
    return tuple(usable), tuple(uncertain)


def derive_facts(
    case: Case, related: Sequence[Case], policy: Policy, eur_usd_rate: Decimal | None = None
) -> Facts:
    receipt, tables = case.receipt, policy.tables
    items, uncertain = usable_items(case, policy)
    related_items = {other.receipt.receipt_id: usable_items(other, policy)[0] for other in related}
    approval_kind = _approval_kind(receipt.pre_approval_ref, tables)

    return Facts(
        items=items,
        uncertain=uncertain,
        approval_kind=approval_kind,
        entity=_entity(receipt.employee_country, tables),
        mcc_tier=tables.mcc_risk.get(receipt.mcc, "low"),
        tables=tables,
        baggage=_baggage(receipt, items, approval_kind, related, related_items),
        otc_trip_total_usd=_otc_trip_total(receipt, items, related, related_items),
    )


def _total(items: Sequence[EngineItem]) -> Decimal:
    return sum((item.amount_usd for item in items), Decimal("0"))


def baggage_eligible(item: EngineItem) -> bool:
    """What the baggage-delay allowance can cover: clothing, and personal-care lines only when
    the classifier marked them as essential toiletries."""
    return item.category == "clothing" or (
        item.category == "personal_care" and item.kind == "essential_toiletry"
    )


def _baggage(receipt, items, approval_kind, related, related_items) -> Baggage | None:
    if approval_kind != "baggage_delay":
        return None
    eligible = tuple(item for item in items if baggage_eligible(item))
    total = _total(eligible)
    for other in related:
        if other.receipt.pre_approval_ref == receipt.pre_approval_ref:
            total += _total([i for i in related_items[other.receipt.receipt_id] if baggage_eligible(i)])
    return Baggage(eligible=eligible, total_usd=total)


def _otc_trip_total(receipt, items, related, related_items) -> Decimal | None:
    if receipt.trip_id is None:
        return None
    total = _total([item for item in items if item.category == "health_otc"])
    for other in related:
        if other.receipt.trip_id == receipt.trip_id:
            total += _total(
                [i for i in related_items[other.receipt.receipt_id] if i.category == "health_otc"]
            )
    return total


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
