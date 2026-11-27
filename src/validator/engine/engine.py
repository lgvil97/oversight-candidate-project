"""Steps 2 and 3 of the engine: run each rule over the facts, then compute the disposition."""

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from validator.engine.catalogue import Policy, RuleSpec
from validator.engine.decision import Decision, Outcome
from validator.engine.disposition import disposition
from validator.engine.facts import Case, Facts, derive_facts, related_cases
from validator.engine.registry import implementations


class EngineInvariantError(Exception):
    """A rule returned something no rule is allowed to return. This is a bug in a rule."""


@dataclass(frozen=True)
class EngineResult:
    receipt_id: str
    decisions: tuple[Decision, ...]  # one per rule evaluated, sorted by rule ID: the audit trace
    disposition: str
    policy_version: str


def evaluate(
    case: Case,
    related: Sequence[Case],
    policy: Policy,
    rule_ids: Collection[str] | None = None,
    eur_usd_rate: Decimal | None = None,
) -> EngineResult:
    """Evaluate one receipt. ``rule_ids`` limits the rules run (the retriever's selection);
    ``None`` runs every implemented rule."""
    rule_fns = implementations(policy)
    selected = sorted(rule_fns) if rule_ids is None else sorted(set(rule_ids) & set(rule_fns))
    facts = derive_facts(case, related, policy, eur_usd_rate)
    decisions = []
    for rule_id in selected:
        spec = policy.rules[rule_id]
        decision = rule_fns[rule_id](case.receipt, facts, policy.params)
        severity = (decision.severity or spec.severity) if decision.outcome == Outcome.VIOLATED else None
        decision = replace(decision, rule_id=rule_id, severity=severity)
        _check_invariants(decision, spec, facts)
        decisions.append(decision)
    return EngineResult(
        receipt_id=case.receipt.receipt_id,
        decisions=tuple(decisions),
        disposition=disposition(decisions),
        policy_version=policy.version,
    )


def evaluate_batch(
    cases: Sequence[Case], policy: Policy, select: Callable[[Case], Collection[str]] | None = None
) -> dict[str, EngineResult]:
    """Evaluate every case, each with the other cases that can change its decisions."""
    seen: set[str] = set()
    for case in cases:
        if case.receipt.receipt_id in seen:
            raise ValueError(f"duplicate receipt ID {case.receipt.receipt_id}")
        seen.add(case.receipt.receipt_id)
    return {
        case.receipt.receipt_id: evaluate(
            case, related_cases(case, cases), policy, rule_ids=select(case) if select else None
        )
        for case in cases
    }


def _check_invariants(decision: Decision, spec: RuleSpec, facts: Facts) -> None:
    """EXC-04, enforced around every rule call."""
    rule_id = decision.rule_id
    if decision.outcome == Outcome.VIOLATED and spec.kind != "exception":
        raise EngineInvariantError(f"{rule_id} is a {spec.kind} rule and cannot raise an exception")
    if decision.outcome == Outcome.SIGNAL and spec.kind != "signal":
        raise EngineInvariantError(f"{rule_id} is an {spec.kind} rule and cannot raise a review signal")
    if decision.outcome != Outcome.VIOLATED:
        if decision.line_ids:
            raise EngineInvariantError(f"{rule_id}: only an exception cites line items")
        return
    if spec.scope == "receipt":
        if decision.line_ids:
            raise EngineInvariantError(f"{rule_id} is a receipt-scope rule and must cite no line items")
        return
    if not decision.line_ids:
        raise EngineInvariantError(f"{rule_id}: an exception about items must cite at least one line")
    usable = {item.line_id: item for item in facts.items}
    uncertain = {item.line_id for item in facts.uncertain}
    for line_id in decision.line_ids:
        if line_id in uncertain:
            raise EngineInvariantError(f"{rule_id} cites {line_id}, an uncertain item")
        if line_id not in usable:
            raise EngineInvariantError(f"{rule_id} cites {line_id}, which is not on the receipt")
        if usable[line_id].category == "service_fee":
            raise EngineInvariantError(f"{rule_id} cites {line_id}, a gratuity or service fee")
