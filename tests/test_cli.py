"""The command line reports a bad input file plainly, without a traceback."""

import sys

import pytest

import validator.__main__ as cli


def test_run_reports_a_receipt_that_cannot_be_read(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "receipts.jsonl"
    bad.write_text('{"receipt_id": "R-1"}\n', encoding="utf-8")
    results = tmp_path / "results.jsonl"
    monkeypatch.setattr(cli, "RECEIPTS_PATH", bad)
    monkeypatch.setattr(cli, "RESULTS_PATH", results)
    monkeypatch.setattr(sys, "argv", ["validator", "run", "--offline"])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert "receipts.jsonl line 1: not a valid receipt" in str(stopped.value)
    assert not results.exists()
