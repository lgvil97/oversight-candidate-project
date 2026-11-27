"""Repeated runs: distinct cache entries per repetition, the summary, and the noise floor."""

import pytest

pytest.importorskip("dspy", reason="the experiments extra is not installed")

from llm_fakes import AnsweringTransport, write_config  # noqa: E402

from experiments.run import Meter, compare, run_variant, summarise  # noqa: E402
from validator.classifier import DirectClassifier  # noqa: E402
from validator.llm import LLMClient  # noqa: E402


@pytest.fixture
def answering(gold):
    categories = {
        line_id: category for answer in gold.values() for line_id, category in answer.categories.items()
    }
    return AnsweringTransport(categories)


def three(receipts):
    return [r for r in receipts if r.receipt_id in ("RCP-001", "RCP-014", "RCP-028")]


def direct(llm, policy):
    return DirectClassifier(llm, policy, purpose="experiment:A")


def test_five_repetitions_give_five_distinct_cache_entries(receipts, gold, policy, tmp_path, answering):
    llm = LLMClient(write_config(tmp_path), transport=answering)
    runs = run_variant(
        "A", direct, 5, llm=llm, policy=policy, receipts=three(receipts), gold=gold, scope=set(gold)
    )
    assert len(runs) == 5
    assert len(answering.calls) == 15  # 3 receipts x 5 repetitions, none served from the cache
    assert len(list((tmp_path / "cache" / "llm").glob("*.json"))) == 15
    assert [run["repetition"] for run in runs] == [0, 1, 2, 3, 4]


def test_each_repetition_reports_its_metrics_tokens_and_cost(receipts, gold, policy, tmp_path, answering):
    llm = LLMClient(write_config(tmp_path), transport=answering)
    (run,) = run_variant(
        "A", direct, 1, llm=llm, policy=policy, receipts=three(receipts), gold=gold, scope=set(gold)
    )
    assert run["metrics"]["dispositions_correct"] == 3
    assert run["metrics"]["macro_f1"] == 1.0
    assert (run["calls"], run["tokens_in"], run["tokens_out"]) == (3, 360, 90)
    assert run["cost_usd"] == pytest.approx(3 * 0.000123)
    assert run["invalid_answers"] == 0 and run["items_left_uncertain"] == 0


def test_a_rebuild_from_the_cache_reports_the_same_tokens_and_cost(
    receipts, gold, policy, tmp_path, answering
):
    config = write_config(tmp_path)
    arguments = dict(policy=policy, receipts=three(receipts), gold=gold, scope=set(gold))
    first = run_variant("A", direct, 2, llm=LLMClient(config, transport=answering), **arguments)
    again = run_variant("A", direct, 2, llm=LLMClient(config, offline=True), **arguments)
    assert again == first


def test_meter_counts_only_the_classifier_calls_of_the_experiment(tmp_path, answering):
    from llm_fakes import HAIKU, MESSAGES, SCHEMA, FakeTransport

    meter = Meter(LLMClient(write_config(tmp_path), transport=FakeTransport()))
    call = dict(model=HAIKU, prompt_version="v1", messages=MESSAGES, schema=SCHEMA, max_tokens=100)
    meter.complete_json(purpose="translator", **call)
    meter.complete_json(purpose="experiment:A", **call, repetition=1)
    assert (meter.calls, meter.tokens_in, meter.tokens_out) == (1, 120, 30)
    assert meter.default_model == HAIKU  # everything else passes through to the client


def test_meter_counts_invalid_answers(tmp_path):
    from llm_fakes import HAIKU, MESSAGES, SCHEMA, FakeTransport

    from validator.llm import InvalidResponse

    meter = Meter(LLMClient(write_config(tmp_path), transport=FakeTransport(content="not json")))
    with pytest.raises(InvalidResponse):
        meter.complete_json(
            model=HAIKU,
            prompt_version="v1",
            purpose="experiment:A",
            messages=MESSAGES,
            schema=SCHEMA,
            max_tokens=100,
        )
    assert meter.invalid_answers == 1


def runs_with(metric_values, metric="macro_f1"):
    return [
        {"repetition": n, "metrics": {metric: value}, "calls": 1, "tokens_in": 100, "tokens_out": 10,
         "cost_usd": 0.001, "invalid_answers": 0, "items_left_uncertain": 0}
        for n, value in enumerate(metric_values)
    ]  # fmt: skip


def test_summary_mean_and_range():
    summary = summarise({"A": runs_with([0.90, 1.00, 0.95])}, metrics=("macro_f1",))
    figures = summary["variants"]["A"]["metrics"]["macro_f1"]
    assert figures["mean"] == pytest.approx(0.95)
    assert (figures["min"], figures["max"]) == (0.90, 1.00)
    assert figures["range"] == pytest.approx(0.10)
    assert summary["variants"]["A"]["cost_usd"]["mean"] == pytest.approx(0.001)
    assert summary["variants"]["A"]["repetitions"] == 3


def test_noise_floor_is_the_largest_within_variant_range():
    summary = summarise(
        {"A": runs_with([0.90, 1.00, 0.95]), "B": runs_with([0.96, 0.98, 0.97])}, metrics=("macro_f1",)
    )
    assert summary["noise_floor"]["macro_f1"] == pytest.approx(0.10)


def test_a_gap_below_the_noise_floor_is_no_difference():
    # Means 0.95 and 0.97: a gap of 0.02 inside run-to-run variation of 0.10.
    summary = summarise(
        {"A": runs_with([0.90, 1.00, 0.95]), "B": runs_with([0.96, 0.98, 0.97])}, metrics=("macro_f1",)
    )
    assert compare(summary, "A", "B")["macro_f1"]["verdict"] == "no difference"


def test_a_gap_above_the_noise_floor_names_the_better_variant():
    summary = summarise(
        {"A": runs_with([0.80, 0.82, 0.81]), "B": runs_with([0.96, 0.98, 0.97])}, metrics=("macro_f1",)
    )
    result = compare(summary, "A", "B")["macro_f1"]
    assert result["verdict"] == "B better"
    assert result["gap"] == pytest.approx(0.16)


def test_for_counts_of_errors_lower_is_better():
    summary = summarise(
        {"A": runs_with([0, 0, 0], "false_positives"), "B": runs_with([3, 3, 4], "false_positives")},
        metrics=("false_positives",),
    )
    assert compare(summary, "A", "B")["false_positives"]["verdict"] == "A better"


def test_identical_runs_have_a_zero_noise_floor_and_no_difference():
    summary = summarise({"A": runs_with([1.0, 1.0]), "B": runs_with([1.0, 1.0])}, metrics=("macro_f1",))
    assert summary["noise_floor"]["macro_f1"] == 0
    assert compare(summary, "A", "B")["macro_f1"]["verdict"] == "no difference"


def test_committed_experiment_summary_matches_an_offline_rebuild():
    """Rebuilding from the committed cache costs nothing and gives the committed file."""
    import json

    from experiments.run import EXPERIMENTS_PATH, build

    committed = json.loads(EXPERIMENTS_PATH.read_text(encoding="utf-8"))
    llm = LLMClient(offline=True)
    rebuilt = build(list(committed["variants"]), committed["repetitions"], llm=llm)
    assert json.loads(json.dumps(rebuilt)) == committed
