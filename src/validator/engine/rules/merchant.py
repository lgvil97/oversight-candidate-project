"""Merchant category rules (merchant-category-risk.md)."""

from validator.engine.decision import Decision, satisfied, signal, violated
from validator.engine.registry import rule


@rule("MCC-01")
def mcc_01(receipt, facts, p) -> Decision:
    """A high-risk merchant category is an exception on its own, whatever the line items say."""
    if facts.mcc_tier == "high":
        return violated((), f"merchant category {receipt.mcc} is high risk")
    return satisfied(f"merchant category {receipt.mcc} is {facts.mcc_tier} risk")


@rule("MCC-02")
def mcc_02(receipt, facts, p) -> Decision:
    """A medium-risk merchant category is a review signal only, and always its own signal."""
    if facts.mcc_tier == "medium":
        return signal(f"merchant category {receipt.mcc} is medium risk")
    return satisfied(f"merchant category {receipt.mcc} is {facts.mcc_tier} risk")
