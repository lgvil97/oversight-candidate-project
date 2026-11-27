"""Stage 5: the exception reporter. Turns the engine's decisions into the output row.

No model is involved. The evidence of an exception is the verbatim sentence from the rule's
policy document, held in the catalogue; its explanation is the sentence the rule function
gave for its decision. Explanations are therefore reproducible and cannot invent facts.
"""

from collections.abc import Sequence

from validator.engine.catalogue import Policy
from validator.engine.decision import Outcome
from validator.engine.engine import EngineResult
from validator.engine.facts import Case
from validator.retriever import RetrievedRule


def build_output(
    case: Case, result: EngineResult, retrieved: Sequence[RetrievedRule], policy: Policy, meta: dict
) -> dict:
    """One output row for a receipt.

    The brief's fields: ``receipt_id``, ``disposition``, ``line_items``, ``exceptions`` and
    ``review_signals``. Added: per line the English text, recipient, item kind and rationale;
    per receipt the full decision trace, the rules retrieved and why, the model, the prompt
    version and the policy version.
    """
    lines = {line.line_id: line for line in case.receipt.line_items}
    return {
        "receipt_id": case.receipt.receipt_id,
        "disposition": result.disposition,
        "line_items": [
            {
                "line_id": item.line_id,
                "description_raw": lines[item.line_id].description_raw,
                "category": item.category,
                "restricted": item.restricted,
                "confidence": float(item.confidence),
                "description_en": item.description_en,
                "recipient": item.recipient.model_dump() if item.recipient else None,
                "kind": item.kind,
                "rationale": item.rationale,
            }
            for item in case.items
        ],
        "exceptions": [
            {
                "rule_id": decision.rule_id,
                "policy_doc": policy.rules[decision.rule_id].doc,
                "severity": decision.severity,
                "line_ids": list(decision.line_ids),
                "evidence": policy.rules[decision.rule_id].quote,
                "explanation": decision.because,
            }
            for decision in result.decisions
            if decision.outcome == Outcome.VIOLATED
        ],
        # A rule that could not be decided is reported here under its own ID, with the reason,
        # so the receipt is reviewed instead of silently passed.
        "review_signals": [
            {"rule_id": decision.rule_id, "reason": decision.because}
            for decision in result.decisions
            if decision.outcome in (Outcome.SIGNAL, Outcome.UNDETERMINED)
        ],
        "trace": [
            {
                "rule_id": decision.rule_id,
                "outcome": decision.outcome.value,
                "severity": decision.severity,
                "line_ids": list(decision.line_ids),
                "because": decision.because,
            }
            for decision in result.decisions
        ],
        "retrieved_rules": [{"rule_id": rule.rule_id, "why": rule.why} for rule in retrieved],
        "model": meta.get("model"),
        "prompt_version": meta.get("prompt_version"),
        "policy_version": result.policy_version,
    }
