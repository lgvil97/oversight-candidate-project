"""Regional rules (regional-addendum.md). REG-01 is with the alcohol rules."""

from validator.engine.decision import Decision, not_applicable, satisfied, undetermined, violated
from validator.engine.registry import rule
from validator.engine.rules.meals import meal_cap


@rule("REG-02")
def reg_02(receipt, facts, p) -> Decision:
    """The APAC daily meal cap. Replaces both MEAL-01 figures and is reported under its own ID."""
    return meal_cap("REG-02", receipt, facts)


@rule("REG-03")
def reg_03(receipt, facts, p) -> Decision:
    """The EMEA daily meal cap, set in euro and converted at the euro rate on the transaction date."""
    return meal_cap("REG-03", receipt, facts)


@rule("REG-04")
def reg_04(receipt, facts, p) -> Decision:
    """An EMEA receipt above the euro threshold must be a valid VAT receipt.

    The data records no VAT number, and the rule says to treat it as missing in that case, so
    every EMEA receipt above the threshold breaks the rule. For a receipt in another currency
    the total is converted at the euro rate, which the receipt does not carry.
    """
    if facts.entity != "EMEA":
        return not_applicable("applies to EMEA employees only")
    if receipt.currency == "EUR" and receipt.total_amount is not None:
        total_eur = receipt.total_amount
    elif receipt.total_amount_usd is not None and facts.eur_usd_rate:
        total_eur = receipt.total_amount_usd / facts.eur_usd_rate
    else:
        return undetermined("the total cannot be converted to euro: no euro rate for the transaction date")
    if total_eur > p.reg04_vat_eur:
        return violated((), f"total of EUR {total_eur:.2f} with no VAT number on record")
    return satisfied(f"total of EUR {total_eur:.2f} is within the VAT threshold")
