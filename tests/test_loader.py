from decimal import Decimal

import pytest
from conftest import RECEIPTS_PATH

from validator.loader import load_receipts


def test_loads_32_receipts_and_79_items(receipts):
    assert len(receipts) == 32
    assert sum(len(r.line_items) for r in receipts) == 79


def test_amounts_are_decimal(receipts):
    assert all(isinstance(i.amount_usd, Decimal) for r in receipts for i in r.line_items)


def test_mcc_is_str(receipts):
    assert all(isinstance(r.mcc, str) for r in receipts)


def test_malformed_receipt_json_raises_clear_error(tmp_path):
    lines = RECEIPTS_PATH.read_text(encoding="utf-8").splitlines()[:2]
    path = tmp_path / "receipts.jsonl"
    path.write_text("\n".join([*lines, "{broken"]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="receipts.jsonl line 3: not valid JSON"):
        load_receipts(path)


def test_json_that_is_not_a_receipt_raises_clear_error(tmp_path):
    lines = RECEIPTS_PATH.read_text(encoding="utf-8").splitlines()[:1]
    path = tmp_path / "receipts.jsonl"
    path.write_text("\n".join([*lines, '{"receipt_id": "R-2"}']) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="receipts.jsonl line 2: not a valid receipt"):
        load_receipts(path)


def test_blank_lines_are_skipped_but_still_counted(tmp_path):
    lines = RECEIPTS_PATH.read_text(encoding="utf-8").splitlines()[:1]
    path = tmp_path / "receipts.jsonl"
    path.write_text("\n".join([*lines, "", "[1, 2]"]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 3"):
        load_receipts(path)
