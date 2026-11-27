"""Step 1 of the engine: everything a rule needs, derived once per receipt.

Rules never read each other's decisions. Whatever decides which rule governs, and which
items a rule may count, is settled here before any rule runs.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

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
class MealDay:
    """One employee's meal receipts on one calendar date, against the cap that governs them."""

    rule_id: str  # MEAL-01, or REG-02 (APAC) or REG-03 (EMEA), which replace it
    cap_usd: Decimal | None  # None when the cap cannot be worked out (see the rule)
    # Set with cap_usd None when it is unknown whether the day is domestic or international:
    # the two caps it could be. The rule still decides when both give the same answer.
    cap_bounds: tuple[Decimal, Decimal] | None
    per_person_usd: Decimal  # the per-person amounts of the day's meal receipts, added together
    receipt_ids: tuple[str, ...]  # the receipts that contribute


@dataclass(frozen=True)
class Gifts:
    """The gift lines of a receipt, partitioned so each line is tested by one rule."""

    gift_cards: tuple[EngineItem, ...]  # GIFT-02 alone
    employee: tuple[EngineItem, ...]  # GIFT-03
    by_recipient: dict[str, tuple[EngineItem, ...]]  # GIFT-01 cap; key is the recipient's name, casefolded
    unnamed: tuple[EngineItem, ...]  # GIFT-01, each line on its own


@dataclass(frozen=True)
class Split:
    """A split transaction (TIME-03): receipts by one employee at one merchant on one date,
    each at or below a threshold and together above it."""

    replaces: tuple[str, ...]  # the thresholds split around: "DOC-01", "MEAL" (the meal cap), "GIFT-01"
    receipt_ids: tuple[str, ...]  # the receipts that take part


# The rule that governs the alcohol on a receipt. Exactly one applies.
AlcoholRegime = Literal["REG-01", "ALC-03", "ALC-02", "ALC-01"]


@dataclass(frozen=True)
class Facts:
    items: tuple[EngineItem, ...]  # items a rule may use, in line order
    uncertain: tuple[EngineItem, ...]  # items below the confidence threshold (EXC-03); used by no other rule
    approval_kind: str | None  # kind of the recorded reference, "unknown", or None when there is none
    entity: str  # APAC, EMEA or GLOBAL, from the employee's country
    mcc_tier: str  # high, medium or low
    total_usd: Decimal | None  # the receipt total in USD; worked out from the rate when not recorded
    tables: Tables
    baggage: "Baggage | None"  # set when a baggage-delay reference is recorded
    otc_trip_total_usd: Decimal | None  # OTC medication across the trip's receipts; None with no trip
    on_premise: bool  # the merchant serves alcohol on the premises (restaurant, bar, hotel)
    is_international: bool | None  # receipt currency differs from the home currency; None when unknown
    attendees: int | None  # the recorded attendee count; None when not recorded or below one
    is_meal_receipt: bool  # as MEAL-01 defines it
    meal_spend_usd: Decimal  # food, drink and gratuity lines; the full total when not itemized
    per_person_usd: Decimal  # meal spend divided by the attendee count, or by one
    meal_day: "MealDay | None"  # set for a meal receipt
    alcohol_regime: (
        AlcoholRegime | None
    )  # the one rule that governs this receipt's alcohol; None with no alcohol
    eur_usd_rate: Decimal | None  # the receipt's own rate when paid in euro, else the supplied rate
    official_lines: tuple[EngineItem, ...]  # everything provided to a government official (GIFT-04)
    gifts: "Gifts"  # the remaining gift lines, each in exactly one group
    split: "Split | None"  # set when the receipt is part of a split transaction (TIME-03)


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

    entity = entity_of(receipt.employee_country, tables)
    attendees = _attendees(receipt)
    on_premise = receipt.mcc in tables.on_premise_mccs
    is_meal, meal_spend, per_person = _meal_basics(receipt, items, tables)
    euro_rate = _euro_rate(receipt, related, eur_usd_rate)

    official_lines, gifts = _gifts(receipt, items, is_meal, tables)
    meal_day = None
    if is_meal:
        meal_day = _meal_day(receipt, per_person, entity, euro_rate, related, related_items, policy)

    return Facts(
        items=items,
        uncertain=uncertain,
        approval_kind=approval_kind,
        entity=entity,
        mcc_tier=tables.mcc_risk.get(receipt.mcc, "low"),
        total_usd=receipt_total_usd(receipt),
        tables=tables,
        baggage=_baggage(receipt, items, approval_kind, related, related_items),
        otc_trip_total_usd=_otc_trip_total(receipt, items, related, related_items),
        on_premise=on_premise,
        is_international=_is_international(receipt, tables),
        attendees=attendees,
        is_meal_receipt=is_meal,
        meal_spend_usd=meal_spend,
        per_person_usd=per_person,
        meal_day=meal_day,
        alcohol_regime=_alcohol_regime(receipt, items, entity, on_premise, attendees, policy),
        eur_usd_rate=euro_rate,
        official_lines=official_lines,
        gifts=gifts,
        split=_split(receipt, items, gifts, meal_day, related, related_items, policy),
    )


def receipt_total_usd(receipt: Receipt) -> Decimal | None:
    """The receipt total in USD: the recorded figure, or the total in the receipt's currency
    multiplied by its conversion rate. None when neither can be had."""
    if receipt.total_amount_usd is not None:
        return receipt.total_amount_usd
    rate = receipt.fx_rate_to_usd
    if rate is None and receipt.currency == "USD":
        rate = Decimal("1")
    if receipt.total_amount is None or rate is None:
        return None
    return receipt.total_amount * rate


def _euro_rate(receipt: Receipt, related: Sequence[Case], supplied: Decimal | None) -> Decimal | None:
    """The euro rate on the transaction date (REG-03, REG-04).

    A euro receipt carries it. Otherwise it is the rate supplied by the caller, or the rate on
    a related euro receipt of the same date. If those receipts disagree, no rate is chosen.
    """
    if receipt.currency == "EUR":
        return receipt.fx_rate_to_usd
    if supplied is not None:
        return supplied
    if receipt.transaction_datetime is None:
        return None
    same_date_rates = {
        other.receipt.fx_rate_to_usd
        for other in related
        if other.receipt.currency == "EUR"
        and other.receipt.fx_rate_to_usd is not None
        and other.receipt.transaction_datetime is not None
        and other.receipt.transaction_datetime.date() == receipt.transaction_datetime.date()
    }
    return same_date_rates.pop() if len(same_date_rates) == 1 else None


def _attendees(receipt: Receipt) -> int | None:
    """A count below one is treated as not recorded."""
    count = receipt.attendee_count
    return count if count is not None and count >= 1 else None


def _is_international(receipt: Receipt, tables: Tables) -> bool | None:
    """MEAL-01: travel is international when the receipt's currency differs from the currency
    of the employee's home country."""
    home = tables.home_currency.get(receipt.employee_country)
    if receipt.currency is None or home is None:
        return None
    return receipt.currency != home


def _meal_basics(
    receipt: Receipt, items: Sequence[EngineItem], tables: Tables
) -> tuple[bool, Decimal, Decimal]:
    """MEAL-01's definitions: (is a meal receipt, meal spend in USD, meal spend per person)."""
    declared_as_meal = receipt.submitted_expense_type in tables.meal_types
    if not receipt.itemized:
        # Not itemized: any receipt declared as a meal type, and its full total is meal spend.
        is_meal = declared_as_meal
        total = receipt_total_usd(receipt)
        spend = total if total is not None else _total(items)
    else:
        is_meal = declared_as_meal and any(item.category in ("food_beverage", "alcohol") for item in items)
        spend = _total([item for item in items if item.category in tables.meal_spend_categories])
    return is_meal, spend, spend / (_attendees(receipt) or 1)


def meal_basics(case: Case, policy: Policy) -> tuple[bool, Decimal, Decimal]:
    """(is a meal receipt, meal spend in USD, meal spend per person) for any case."""
    return _meal_basics(case.receipt, usable_items(case, policy)[0], policy.tables)


def _meal_day(receipt, per_person, entity, euro_rate, related, related_items, policy: Policy) -> MealDay:
    """Per day: the per-person amounts of all of one employee's meal receipts on the same
    calendar date, added together. The entity decides which rule and cap govern."""
    params, tables = policy.params, policy.tables
    day = [(receipt, per_person)]
    if receipt.transaction_datetime is not None:
        for other in related:
            o = other.receipt
            same_day = (
                o.employee_id == receipt.employee_id
                and o.transaction_datetime is not None
                and o.transaction_datetime.date() == receipt.transaction_datetime.date()
            )
            if same_day:
                other_is_meal, _, other_per_person = _meal_basics(o, related_items[o.receipt_id], tables)
                if other_is_meal:
                    day.append((o, other_per_person))

    bounds = None
    if entity == "APAC":
        rule_id, cap = "REG-02", params.reg02_cap_usd
    elif entity == "EMEA":
        # EUR 70 converted at the euro rate on the transaction date; unknown without that rate.
        rule_id, cap = "REG-03", (params.reg03_cap_eur * euro_rate if euro_rate is not None else None)
    else:
        # Domestic or international only chooses the cap; on a day that mixes the two, the higher applies.
        rule_id = "MEAL-01"
        international = [_is_international(r, tables) for r, _ in day]
        if any(flag is True for flag in international):
            cap = params.meal_cap_international_usd
        elif any(flag is None for flag in international):
            # A home currency missing from the table, or a receipt with no currency recorded.
            cap, bounds = None, (params.meal_cap_domestic_usd, params.meal_cap_international_usd)
        else:
            cap = params.meal_cap_domestic_usd
    return MealDay(
        rule_id=rule_id,
        cap_usd=cap,
        cap_bounds=bounds,
        per_person_usd=sum((amount for _, amount in day), Decimal("0")),
        receipt_ids=tuple(sorted(r.receipt_id for r, _ in day)),
    )


def _gifts(receipt, items, is_meal_receipt: bool, tables: Tables) -> tuple[tuple[EngineItem, ...], Gifts]:
    """Decide which lines are gifts and which rule tests each one. The order matters.

    1. Lines provided to a government official are taken first, from every line whatever its
       category, because GIFT-04 covers meals as well as gifts. A gratuity is never cited (EXC-04).
    2. Of the rest, a line is a gift when the receipt is declared as Client Gifts or the line
       names who it is for. The item's category alone does not make it a gift.
    3. Gratuities are not gifts, and food and drink consumed at a meal are not gifts under
       GIFT-01 even when a guest is named: the meal rules govern them.
    4. Each remaining gift goes to exactly one group: gift cards (GIFT-02 alone, left out of
       the cap); gifts to employees (GIFT-03); gifts to a named client, grouped by recipient
       (a recipient of unclear type is treated as a client or prospect); unnamed gifts.
    """
    official = tuple(
        item
        for item in items
        if item.recipient is not None
        and item.recipient.type == "government_official"
        and item.category != "service_fee"
    )
    official_ids = {item.line_id for item in official}
    declared_as_gifts = receipt.submitted_expense_type in tables.gift_declared_types

    gift_cards, employee, unnamed = [], [], []
    by_recipient: dict[str, list[EngineItem]] = {}
    for item in items:
        if item.line_id in official_ids:
            continue
        if not (declared_as_gifts or item.recipient is not None):
            continue
        if item.category == "service_fee":
            continue
        if is_meal_receipt and item.category in ("food_beverage", "alcohol"):
            continue
        if item.category == "gift_card":
            gift_cards.append(item)
        elif item.recipient is None:
            unnamed.append(item)
        elif item.recipient.type == "employee":
            employee.append(item)
        else:
            by_recipient.setdefault(item.recipient.name.strip().casefold(), []).append(item)
    gifts = Gifts(
        gift_cards=tuple(gift_cards),
        employee=tuple(employee),
        by_recipient={name: tuple(lines) for name, lines in sorted(by_recipient.items())},
        unnamed=tuple(unnamed),
    )
    return official, gifts


def _split(
    receipt, items, gifts: Gifts, meal_day: MealDay | None, related, related_items, policy
) -> Split | None:
    """TIME-03. The group is every receipt by the same employee, at the same merchant (by name),
    on the same calendar date. It is a split when each receipt is at or below a threshold and
    together they are above it. Three thresholds are tested:

    - the itemization threshold (DOC-01), when every receipt in the group is non-itemized;
    - the employee's meal cap, per person, over the group's meal receipts;
    - the gift cap, for one recipient's gifts across the group.
    """
    if receipt.merchant_name is None or receipt.transaction_datetime is None:
        return None
    params, tables = policy.params, policy.tables

    def same_group(other: Receipt) -> bool:
        return (
            other.employee_id == receipt.employee_id
            and other.merchant_name is not None
            and other.merchant_name.strip().casefold() == receipt.merchant_name.strip().casefold()
            and other.transaction_datetime is not None
            and other.transaction_datetime.date() == receipt.transaction_datetime.date()
        )

    group = [(receipt, items)]
    group += [(o.receipt, related_items[o.receipt.receipt_id]) for o in related if same_group(o.receipt)]
    if len(group) < 2:
        return None

    def is_split(amounts: list[Decimal], threshold: Decimal) -> bool:
        return len(amounts) >= 2 and all(a <= threshold for a in amounts) and sum(amounts) > threshold

    replaces, members = [], set()

    totals = [receipt_total_usd(r) for r, _ in group]
    if (
        all(not r.itemized for r, _ in group)
        and None not in totals
        and is_split(totals, params.doc01_itemization_usd)
    ):
        replaces.append("DOC-01")
        members.update(r.receipt_id for r, _ in group)

    if meal_day is not None and meal_day.cap_usd is not None:
        meals = [(r, _meal_basics(r, its, tables)) for r, its in group]
        meals = [(r, per_person) for r, (is_meal, _, per_person) in meals if is_meal]
        if is_split([per_person for _, per_person in meals], meal_day.cap_usd):
            replaces.append("MEAL")
            members.update(r.receipt_id for r, _ in meals)

    group_gifts = [(receipt, gifts)]
    group_gifts += [(r, _gifts(r, its, _meal_basics(r, its, tables)[0], tables)[1]) for r, its in group[1:]]
    for name in gifts.by_recipient:
        with_recipient = [(r, _total(g.by_recipient[name])) for r, g in group_gifts if name in g.by_recipient]
        if is_split([amount for _, amount in with_recipient], params.gift01_cap_usd):
            if "GIFT-01" not in replaces:
                replaces.append("GIFT-01")
            members.update(r.receipt_id for r, _ in with_recipient)

    if not replaces:
        return None
    return Split(replaces=tuple(replaces), receipt_ids=tuple(sorted(members)))


def _alcohol_regime(receipt, items, entity, on_premise, attendees, policy: Policy) -> AlcoholRegime | None:
    """The alcohol decision table, checked in this order:

    1. APAC employee: REG-01 replaces ALC-01, ALC-02 and ALC-03.
    2. A merchant that is not a restaurant, bar or hotel: retail, governed by ALC-03 alone.
       (MCC-03: a bar is on-premise and never retail.)
    3. Client Entertainment with the minimum attendee count recorded: ALC-01 permits the
       alcohol, and ALC-02 checks the per-attendee cap.
    4. Anything else on-premise: ALC-01.
    """
    if not any(item.category == "alcohol" for item in items):
        return None
    if entity == "APAC":
        return "REG-01"
    if not on_premise:
        return "ALC-03"
    permitted_type = receipt.submitted_expense_type in policy.tables.alc01_permitted_types
    if permitted_type and attendees is not None and attendees >= policy.params.alc01_min_attendees:
        return "ALC-02"
    return "ALC-01"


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


def entity_of(country: str, tables: Tables) -> str:
    """The employee's regional entity, from their country. Any country not listed is GLOBAL."""
    for entity, countries in tables.entities.items():
        if country in countries:
            return entity
    return "GLOBAL"
