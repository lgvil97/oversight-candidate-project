"""The five stages, end to end: normalise, classify, retrieve, evaluate, report."""

import json
import os
from collections.abc import Sequence
from pathlib import Path

from validator.classifier import Classifier
from validator.engine.catalogue import Policy
from validator.engine.engine import evaluate_batch
from validator.engine.facts import Case
from validator.llm import LLMClient
from validator.models import Receipt
from validator.normaliser import normalise
from validator.reporter import build_output
from validator.retriever import retrieve


def run_pipeline(
    receipts: Sequence[Receipt],
    *,
    llm: LLMClient,
    policy: Policy,
    classifier: Classifier,
    repetition: int = 0,
) -> list[dict]:
    """One output row per receipt, in input order.

    The receipts are classified one by one and then evaluated together, because a decision on
    one receipt can depend on another (a day's meals, a trip's medication, a split).
    """
    seen: set[str] = set()
    for receipt in receipts:
        if receipt.receipt_id in seen:
            raise ValueError(f"duplicate receipt ID {receipt.receipt_id}")
        seen.add(receipt.receipt_id)

    cases = []
    for receipt in receipts:
        items = normalise(receipt, llm)  # stage 1
        classified = classifier.classify(receipt, items, repetition=repetition)  # stage 2
        cases.append(Case(receipt=receipt, items=classified))

    meta = {"model": getattr(classifier, "model", None), "prompt_version": classifier.prompt_version}
    return report_cases(cases, policy, meta)


def report_cases(cases: Sequence[Case], policy: Policy, meta: dict) -> list[dict]:
    """Stages 3 to 5 for cases that are already classified: retrieve, evaluate, report."""
    retrieved = {case.receipt.receipt_id: retrieve(case.receipt, case.items, policy) for case in cases}
    results = evaluate_batch(
        cases, policy, select=lambda case: [rule.rule_id for rule in retrieved[case.receipt.receipt_id]]
    )
    return [
        build_output(case, results[case.receipt.receipt_id], retrieved[case.receipt.receipt_id], policy, meta)
        for case in cases
    ]


def write_jsonl_atomic(rows: list[dict], path: Path) -> None:
    """Write one JSON object per line to a temporary file, then rename it into place, so a
    reader never sees a half-written file and a failure leaves the previous file untouched."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(temporary, path)


def run_to_file(receipts: Sequence[Receipt], path: Path, **pipeline_arguments) -> list[dict]:
    """Run the pipeline and write the rows. Nothing is written unless every receipt succeeded."""
    rows = run_pipeline(receipts, **pipeline_arguments)
    write_jsonl_atomic(rows, path)
    return rows
