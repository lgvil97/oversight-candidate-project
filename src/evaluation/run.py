"""The evaluation runner: ``python -m evaluation``.

Four configurations on the same measures, each on the 28 in-scope receipts, so a wrong
answer can be attributed to a stage:

    keyword_only    keyword categories, keyword disposition (the system being replaced)
    keyword_engine  keyword categories through the policy engine
    model_engine    the model's categories through the policy engine (the committed results)
    gold_engine     the correct categories through the policy engine (isolates the engine)

It makes no paid call: model responses come from the committed cache.
"""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from evaluation.gold import IN_SCOPE_EXCLUDED, gold_cases, load_gold, load_recipients
from evaluation.metrics import evaluate_outputs
from validator.baseline import KeywordBaseline, keyword_disposition
from validator.engine.catalogue import load_policy
from validator.llm import LLMClient
from validator.loader import load_receipts
from validator.normaliser import normalise
from validator.pipeline import report_cases, run_pipeline, write_jsonl_atomic

_REPO_ROOT = Path(__file__).resolve().parents[2]
RECEIPTS_PATH = _REPO_ROOT / "data" / "receipts.jsonl"
RESULTS_PATH = _REPO_ROOT / "outputs" / "results.jsonl"
BASELINE_PATH = _REPO_ROOT / "outputs" / "baseline.jsonl"
METRICS_PATH = _REPO_ROOT / "outputs" / "metrics.json"
HISTORY_PATH = _REPO_ROOT / "outputs" / "run_history.jsonl"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def keyword_only_rows(receipts, llm: LLMClient, policy) -> list[dict]:
    """The baseline on its own: keyword categories and a disposition of flag on any hit."""
    baseline = KeywordBaseline(policy)
    rows = []
    for receipt in receipts:
        items = baseline.classify(receipt, normalise(receipt, llm))
        lines = {line.line_id: line for line in receipt.line_items}
        rows.append(
            {
                "receipt_id": receipt.receipt_id,
                "disposition": keyword_disposition(items),
                "line_items": [
                    {
                        "line_id": item.line_id,
                        "description_raw": lines[item.line_id].description_raw,
                        "category": item.category,
                        "restricted": item.restricted,
                        "confidence": float(item.confidence),
                        "rationale": item.rationale,
                    }
                    for item in items
                ],
                "exceptions": [],
                "review_signals": [],
            }
        )
    return rows


def build_metrics() -> dict:
    """Every configuration's measures, computed offline."""
    return _evaluate()[0]


def _evaluate() -> tuple[dict, list[dict]]:
    receipts = load_receipts(RECEIPTS_PATH)
    gold = load_gold(RECEIPTS_PATH)
    policy = load_policy()
    llm = LLMClient(offline=True)
    in_scope = {receipt.receipt_id for receipt in receipts} - IN_SCOPE_EXCLUDED

    model_rows = read_jsonl(RESULTS_PATH)
    baseline_rows = keyword_only_rows(receipts, llm, policy)
    keyword_engine_rows = run_pipeline(receipts, llm=llm, policy=policy, classifier=KeywordBaseline(policy))
    gold_rows = report_cases(
        gold_cases(receipts, gold, load_recipients()), policy, {"model": None, "prompt_version": "none"}
    )

    metrics = {
        "scope": {
            "receipts_in_scope": len(in_scope),
            "receipts_excluded": sorted(IN_SCOPE_EXCLUDED),
            "note": "The four excluded receipts are the timing cases, reported separately.",
        },
        "model": model_rows[0]["model"],
        "prompt_version": model_rows[0]["prompt_version"],
        "policy_version": policy.version,
        "results_sha256": hashlib.sha256(RESULTS_PATH.read_bytes()).hexdigest(),
        "configurations": {
            "keyword_only": evaluate_outputs(baseline_rows, gold, in_scope),
            "keyword_engine": evaluate_outputs(keyword_engine_rows, gold, in_scope),
            "model_engine": evaluate_outputs(model_rows, gold, in_scope),
            "gold_engine": evaluate_outputs(gold_rows, gold, in_scope),
        },
        "model_engine_all_32": evaluate_outputs(model_rows, gold, set(gold)),
        "model_engine_timing_4": evaluate_outputs(model_rows, gold, IN_SCOPE_EXCLUDED),
    }
    return metrics, baseline_rows


def _history_line(metrics: dict) -> dict:
    headline = metrics["configurations"]["model_engine"]
    return {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "results_sha256": metrics["results_sha256"],
        "model": metrics["model"],
        "prompt_version": metrics["prompt_version"],
        "policy_version": metrics["policy_version"],
        "n_receipts": headline["n_receipts"],
        "macro_f1": headline["macro_f1"],
        "restricted_f1": headline["restricted_f1"],
        "categories_correct": headline["categories_correct"],
        "dispositions_correct": headline["dispositions_correct"],
        "false_positives": headline["false_positives"]["count"],
        "missed_violations": headline["missed_violations"]["count"],
    }


def main() -> None:
    metrics, baseline_rows = _evaluate()
    write_jsonl_atomic(baseline_rows, BASELINE_PATH)
    METRICS_PATH.write_text(json.dumps(metrics, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # One history line per distinct results file, so re-running the evaluation adds nothing.
    history = read_jsonl(HISTORY_PATH) if HISTORY_PATH.exists() else []
    if metrics["results_sha256"] not in {line["results_sha256"] for line in history}:
        with HISTORY_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(_history_line(metrics)) + "\n")

    header = ("configuration", "macro F1", "restr. F1", "dispositions", "false pos.", "missed")
    print(f"{header[0]:<16}{header[1]:>9}{header[2]:>10}{header[3]:>14}{header[4]:>12}{header[5]:>9}")
    for name, m in metrics["configurations"].items():
        fp, missed = m["false_positives"], m["missed_violations"]
        print(
            f"{name:<16}{m['macro_f1']:>9.3f}{m['restricted_f1']:>10.3f}"
            f"{m['dispositions_correct']:>8}/{m['n_receipts']:<5}"
            f"{fp['count']:>7}/{fp['of']:<4}{missed['count']:>5}/{missed['of']:<3}"
        )
    print(f"written: {METRICS_PATH.relative_to(_REPO_ROOT)}, {BASELINE_PATH.relative_to(_REPO_ROOT)}")
