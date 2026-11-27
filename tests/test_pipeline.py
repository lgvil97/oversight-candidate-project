"""The five stages end to end, with a stand-in for the model."""

import json

import pytest
from llm_fakes import AnsweringTransport, write_config

from validator.classifier import DirectClassifier
from validator.llm import BudgetExceeded, LLMClient
from validator.pipeline import run_pipeline, run_to_file, write_jsonl_atomic


@pytest.fixture
def answering(gold):
    categories = {
        line_id: category for answer in gold.values() for line_id, category in answer.categories.items()
    }
    return AnsweringTransport(categories)


def pick(receipts, *receipt_ids):
    return [next(r for r in receipts if r.receipt_id == receipt_id) for receipt_id in receipt_ids]


def test_pipeline_end_to_end_with_recorded_responses(receipts, policy, tmp_path, answering):
    llm = LLMClient(write_config(tmp_path), transport=answering)
    rows = run_pipeline(
        pick(receipts, "RCP-001", "RCP-014", "RCP-028"),
        llm=llm,
        policy=policy,
        classifier=DirectClassifier(llm, policy),
    )
    assert [(row["receipt_id"], row["disposition"]) for row in rows] == [
        ("RCP-001", "pass"),
        ("RCP-014", "flag"),
        ("RCP-028", "review"),
    ]
    assert [e["rule_id"] for e in rows[1]["exceptions"]] == ["ALC-03", "DOC-03", "HOUSE-01"]
    assert rows[1]["line_items"][3]["rationale"] == "recorded answer"
    assert rows[0]["model"] == "anthropic/claude-haiku-5.5" and rows[0]["prompt_version"] == "v1"
    assert len(answering.calls) == 3  # one classification per receipt; no translation needed


def test_translated_text_reaches_the_output(receipts, policy, tmp_path, answering):
    llm = LLMClient(write_config(tmp_path), transport=answering)
    (row,) = run_pipeline(
        pick(receipts, "RCP-031"), llm=llm, policy=policy, classifier=DirectClassifier(llm, policy)
    )
    assert len(answering.calls) == 2  # translator, then classifier
    assert row["line_items"][0]["description_raw"] == "Limpeza a seco - 2 camisas"
    assert (
        row["line_items"][0]["description_en"] == "Limpeza a seco - 2 camisas"
    )  # the stand-in echoes the text
    assert [e["rule_id"] for e in row["exceptions"]] == ["LAUNDRY-01"]


def test_receipts_are_evaluated_together(receipts, policy, tmp_path, answering):
    # RCP-020 and RCP-021 are a split only when the engine sees both.
    llm = LLMClient(write_config(tmp_path), transport=answering)
    rows = run_pipeline(
        pick(receipts, "RCP-021", "RCP-020"), llm=llm, policy=policy, classifier=DirectClassifier(llm, policy)
    )
    assert [row["receipt_id"] for row in rows] == ["RCP-021", "RCP-020"]  # input order is kept
    assert all([e["rule_id"] for e in row["exceptions"]] == ["TIME-03"] for row in rows)


def test_duplicate_receipt_id_is_an_error(receipts, policy, tmp_path, answering):
    llm = LLMClient(write_config(tmp_path), transport=answering)
    with pytest.raises(ValueError, match="RCP-001"):
        run_pipeline(
            pick(receipts, "RCP-001", "RCP-001"),
            llm=llm,
            policy=policy,
            classifier=DirectClassifier(llm, policy),
        )
    assert not answering.calls


def test_write_jsonl_atomic(tmp_path):
    path = tmp_path / "outputs" / "results.jsonl"
    write_jsonl_atomic([{"receipt_id": "A", "text": "café"}, {"receipt_id": "B"}], path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["receipt_id"] for line in lines] == ["A", "B"]
    assert "café" in lines[0]
    write_jsonl_atomic([{"receipt_id": "C"}], path)
    assert path.read_text(encoding="utf-8") == '{"receipt_id": "C"}\n'
    assert [p.name for p in path.parent.iterdir()] == ["results.jsonl"]


def test_failed_run_leaves_previous_results_intact(receipts, policy, tmp_path, answering):
    results = tmp_path / "outputs" / "results.jsonl"
    results.parent.mkdir(parents=True)
    results.write_text('{"receipt_id": "previous run"}\n', encoding="utf-8")
    # The run cap lets the first classification through and refuses the second.
    answering.cost = "0.0020"
    llm = LLMClient(write_config(tmp_path, run_cap_usd="0.0025"), transport=answering)
    with pytest.raises(BudgetExceeded):
        run_to_file(
            pick(receipts, "RCP-001", "RCP-014"),
            results,
            llm=llm,
            policy=policy,
            classifier=DirectClassifier(llm, policy),
        )
    assert len(answering.calls) == 1
    assert results.read_text(encoding="utf-8") == '{"receipt_id": "previous run"}\n'
    assert sorted(p.name for p in results.parent.iterdir()) == ["results.jsonl", "spend_ledger.jsonl"]


def test_offline_run_with_an_empty_cache_stops_with_a_clear_error(receipts, policy, tmp_path):
    from validator.llm import CacheMiss

    results = tmp_path / "outputs" / "results.jsonl"
    llm = LLMClient(write_config(tmp_path), offline=True)
    with pytest.raises(CacheMiss, match="offline"):
        run_to_file(
            pick(receipts, "RCP-001"),
            results,
            llm=llm,
            policy=policy,
            classifier=DirectClassifier(llm, policy),
        )
    assert not results.exists()


def test_committed_cache_reproduces_committed_results(receipts, policy):
    """The offline re-run: no key, no network, no spend, and the same file as the one committed."""
    from validator.__main__ import RESULTS_PATH

    llm = LLMClient(offline=True)
    ledger_before = llm.ledger_path.read_text(encoding="utf-8")
    rows = run_pipeline(receipts, llm=llm, policy=policy, classifier=DirectClassifier(llm, policy))
    committed = [json.loads(line) for line in RESULTS_PATH.read_text(encoding="utf-8").splitlines()]
    assert rows == committed
    assert llm.ledger_path.read_text(encoding="utf-8") == ledger_before
