from decimal import Decimal


def test_loads_32_receipts_and_79_items(receipts):
    assert len(receipts) == 32
    assert sum(len(r.line_items) for r in receipts) == 79


def test_amounts_are_decimal(receipts):
    assert all(isinstance(i.amount_usd, Decimal) for r in receipts for i in r.line_items)


def test_mcc_is_str(receipts):
    assert all(isinstance(r.mcc, str) for r in receipts)
