"""Stage 3: the policy retriever. Deterministic; no embeddings and no model.

It selects the rules that could apply to a receipt by matching each catalogue entry's
triggers against the receipt's metadata and its confident item categories, and returns each
selected rule with its policy text and the reason it was selected. The engine then evaluates
only what was retrieved.

Triggers are deliberately coarse: the rule function decides precisely. What is tested is
that retrieval never costs a finding: the engine's exceptions, signals and disposition over
the retrieved rules equal those over all rules.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from validator.engine.catalogue import Policy
from validator.engine.facts import Case, EngineItem, entity_of, usable_items
from validator.models import ClassifiedItem, Receipt


@dataclass(frozen=True)
class RetrievedRule:
    rule_id: str
    doc: str
    text: str  # the rule's text from its policy document
    why: str  # the reason it was retrieved


@dataclass(frozen=True)
class _Context:
    """What triggers are matched against."""

    receipt: Receipt
    items: tuple[EngineItem, ...]  # confident items only
    has_uncertain: bool
    entity: str
    mcc_tier: str


def retrieve(receipt: Receipt, items: Sequence[ClassifiedItem], policy: Policy) -> tuple[RetrievedRule, ...]:
    """The rules that could apply, sorted by rule ID. Mechanics are never retrieved."""
    confident, uncertain = usable_items(Case(receipt=receipt, items=tuple(items)), policy)
    context = _Context(
        receipt=receipt,
        items=confident,
        has_uncertain=bool(uncertain),
        entity=entity_of(receipt.employee_country, policy.tables),
        mcc_tier=policy.tables.mcc_risk.get(receipt.mcc, "low"),
    )
    retrieved = []
    for rule_id in sorted(policy.rules):
        spec = policy.rules[rule_id]
        if spec.kind == "mechanic":
            continue
        why = _match(spec.triggers, context)
        if why is not None:
            retrieved.append(RetrievedRule(rule_id=rule_id, doc=spec.doc, text=spec.text, why=why))
    return tuple(retrieved)


def _match(triggers: dict, context: _Context) -> str | None:
    """The reason the triggers match, or None. ``any_of`` lists alternative trigger sets."""
    if "any_of" in triggers:
        for alternative in triggers["any_of"]:
            why = _match_all(alternative, context)
            if why is not None:
                return why
        return None
    return _match_all(triggers, context)


def _match_all(triggers: dict, context: _Context) -> str | None:
    """Every key must match; a key matches when any of its values does."""
    reasons = []
    for key, wanted in triggers.items():
        reason = _match_one(key, wanted, context)
        if reason is None:
            return None
        reasons.append(reason)
    return "; ".join(reasons)


def _lines(items: Sequence[EngineItem]) -> str:
    return ", ".join(item.line_id for item in items)


def _match_one(key: str, wanted, context: _Context) -> str | None:
    receipt, items = context.receipt, context.items
    if key == "always":
        return "applies to every receipt" if wanted else None
    if key == "has_uncertain":
        return "an item's category is uncertain" if context.has_uncertain == wanted else None
    if key == "has_recipient":
        named = [item for item in items if item.recipient is not None]
        return f"a recipient is named on {_lines(named)}" if bool(named) == wanted and named else None
    if key == "categories":
        found = [item for item in items if item.category in wanted]
        return (
            f"category {', '.join(sorted({i.category for i in found}))} on {_lines(found)}" if found else None
        )
    if key == "kinds":
        found = [item for item in items if item.kind in wanted]
        return f"item kind {', '.join(sorted({i.kind for i in found}))} on {_lines(found)}" if found else None
    if key == "recipient_types":
        found = [item for item in items if item.recipient is not None and item.recipient.type in wanted]
        kinds = ", ".join(sorted({i.recipient.type for i in found}))
        return f"recipient of type {kinds} on {_lines(found)}" if found else None
    if key == "mcc_tier":
        return (
            f"merchant category {receipt.mcc} is {context.mcc_tier} risk"
            if context.mcc_tier in wanted
            else None
        )
    if key == "declared_types":
        declared = receipt.submitted_expense_type
        return f"declared as {declared}" if declared in wanted else None
    if key == "entities":
        return f"{context.entity} employee" if context.entity in wanted else None
    raise ValueError(f"unknown trigger key {key!r}")  # the catalogue check rejects these at load
