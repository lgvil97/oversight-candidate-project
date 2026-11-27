"""Receipt documentation rules (receipt-documentation-requirements.md). All cite no line items."""

from validator.engine.decision import Decision, not_applicable, satisfied, undetermined, usd, violated
from validator.engine.registry import rule


@rule("DOC-01")
def doc_01(receipt, facts, p) -> Decision:
    """A receipt above the itemization threshold must be itemized."""
    if receipt.itemized and receipt.line_items:
        return satisfied("the receipt is itemized")
    # A receipt marked as itemized that lists nothing cannot be audited either: it is judged
    # as not itemized.
    if facts.total_usd is None:
        return undetermined("the receipt is not itemized and shows no total that can be compared in USD")
    if facts.total_usd > p.doc01_itemization_usd:
        return violated((), f"not itemized, and its total {usd(facts.total_usd)} is above the threshold")
    if facts.split is not None and "DOC-01" in facts.split.replaces:
        return not_applicable("TIME-03 reports the split around the itemization threshold")
    return satisfied(f"not itemized, but its total {usd(facts.total_usd)} is within the threshold")


@rule("DOC-02")
def doc_02(receipt, facts, p) -> Decision:
    """A receipt must show the merchant name, the transaction date and the total."""
    shown = {
        "merchant name": bool(receipt.merchant_name and receipt.merchant_name.strip()),
        "transaction date": receipt.transaction_datetime is not None,
        "total": receipt.total_amount is not None,
    }
    missing = [name for name, present in shown.items() if not present]
    if missing:
        return violated((), f"the receipt does not show: {', '.join(missing)}")
    return satisfied("merchant name, transaction date and total are shown")


@rule("DOC-03")
def doc_03(receipt, facts, p) -> Decision:
    """The receipt is misclassified when none of its items belongs to a category the declared
    expense type covers. Reported in addition to any exception raised by the items themselves.

    Service fees and `other` items are ignored for the test, and so are uncertain items,
    which are in no rule's calculation.
    """
    tested = [item for item in facts.items if item.category not in facts.tables.doc03_ignored]
    if not tested:
        return not_applicable("no items left to test once service fees and `other` items are set aside")
    covered = facts.tables.doc03_coverage.get(receipt.submitted_expense_type)
    if covered is None:
        return undetermined(f"declared type {receipt.submitted_expense_type!r} is not in the coverage table")
    if any(item.category in covered for item in tested):
        return satisfied(f"at least one item is in a category that {receipt.submitted_expense_type} covers")
    found = ", ".join(sorted({item.category for item in tested}))
    return violated((), f"declared as {receipt.submitted_expense_type}, but its items are {found}")


@rule("DOC-04")
def doc_04(receipt, facts, p) -> Decision:
    """A receipt in a currency other than USD must record the currency and the conversion rate."""
    if receipt.currency is None:
        return violated((), "the transaction currency is not recorded")
    if receipt.currency != "USD" and receipt.fx_rate_to_usd is None:
        return violated((), f"paid in {receipt.currency} with no conversion rate recorded")
    return satisfied("currency and conversion rate are recorded")
