"""The measures, computed from output rows and the correct answers.

An exception matches an answer when it is on the same receipt with the same rule ID. Review
signals match on receipt and rule ID. Evidence is measured over matched exceptions only.
"""

from collections.abc import Collection, Sequence

from evaluation.gold import Gold

DISPOSITIONS = ("flag", "review", "pass")


def _f1(true_positive: int, false_positive: int, false_negative: int) -> float:
    if true_positive == 0:
        return 0.0
    precision = true_positive / (true_positive + false_positive)
    recall = true_positive / (true_positive + false_negative)
    return 2 * precision * recall / (precision + recall)


def macro_f1(gold: Sequence[str], pred: Sequence[str]) -> float:
    """The mean of the per-category F1 scores, over the categories present in the answers.
    A category the system never predicts scores 0."""
    scores = []
    for category in sorted(set(gold)):
        true_positive = sum(g == category and p == category for g, p in zip(gold, pred, strict=True))
        false_positive = sum(g != category and p == category for g, p in zip(gold, pred, strict=True))
        false_negative = sum(g == category and p != category for g, p in zip(gold, pred, strict=True))
        scores.append(_f1(true_positive, false_positive, false_negative))
    return sum(scores) / len(scores) if scores else 1.0


def restricted_f1(gold: Sequence[bool], pred: Sequence[bool]) -> float:
    """F1 on the restricted decision, with restricted as the positive class."""
    if not any(gold) and not any(pred):
        return 1.0
    true_positive = sum(g and p for g, p in zip(gold, pred, strict=True))
    false_positive = sum(not g and p for g, p in zip(gold, pred, strict=True))
    false_negative = sum(g and not p for g, p in zip(gold, pred, strict=True))
    return _f1(true_positive, false_positive, false_negative)


def confusion(gold: Sequence[str], pred: Sequence[str]) -> dict[str, dict[str, int]]:
    """Disposition confusion matrix: rows are the answers, columns are what the system gave."""
    table = {g: {p: 0 for p in DISPOSITIONS} for g in DISPOSITIONS}
    for g, p in zip(gold, pred, strict=True):
        table[g][p] += 1
    return table


def false_positives(gold_disp: dict[str, str], pred_disp: dict[str, str]) -> int:
    """Clean receipts (pass in the answers) that the system sent to flag or review."""
    return sum(pred_disp[r] != "pass" for r, g in gold_disp.items() if g == "pass")


def missed_violations(gold_disp: dict[str, str], pred_disp: dict[str, str]) -> int:
    """Receipts flagged in the answers that the system gave pass or review."""
    return sum(pred_disp[r] != "flag" for r, g in gold_disp.items() if g == "flag")


def _raised(row: dict) -> tuple[dict[str, list[str]], set[str]]:
    """(exceptions as rule ID -> cited lines, signal rule IDs) of an output row."""
    exceptions = {e["rule_id"]: sorted(e["line_ids"]) for e in row.get("exceptions", [])}
    signals = {s["rule_id"] for s in row.get("review_signals", [])}
    return exceptions, signals


def per_rule(gold: dict[str, Gold], outputs: list[dict]) -> dict[str, dict]:
    """For every rule in the answers or in the output: expected, raised, matched, precision
    and recall. A rule in the answers that is never raised has recall 0 and no precision."""
    counts: dict[str, dict[str, int]] = {}

    def count(rule_id: str, field: str) -> None:
        counts.setdefault(rule_id, {"expected": 0, "raised": 0, "matched": 0})[field] += 1

    for row in outputs:
        answer = gold[row["receipt_id"]]
        exceptions, signals = _raised(row)
        expected_exceptions = {e.rule_id for e in answer.exceptions}
        for expected, raised in ((expected_exceptions, set(exceptions)), (set(answer.signals), signals)):
            for rule_id in expected:
                count(rule_id, "expected")
            for rule_id in raised:
                count(rule_id, "raised")
            for rule_id in expected & raised:
                count(rule_id, "matched")
    return {
        rule_id: {
            **c,
            "precision": c["matched"] / c["raised"] if c["raised"] else None,
            "recall": c["matched"] / c["expected"] if c["expected"] else None,
        }
        for rule_id, c in sorted(counts.items())
    }


def evidence_exactness(gold: dict[str, Gold], outputs: list[dict]) -> float | None:
    """Over the exceptions that match an answer: the share whose cited lines equal the
    answer's exactly. None when no exception matches."""
    matched = exact = 0
    for row in outputs:
        exceptions, _ = _raised(row)
        for expected in gold[row["receipt_id"]].exceptions:
            if expected.rule_id in exceptions:
                matched += 1
                exact += exceptions[expected.rule_id] == sorted(expected.line_ids)
    return exact / matched if matched else None


def calibration(gold: dict[str, Gold], outputs: list[dict], edges=(0.5, 0.7, 0.9)) -> list[dict]:
    """Classifier confidence against correctness: for each confidence bucket, how many items
    fall in it and how many of those have the correct category."""
    labels = [f"below {edges[0]}"]
    labels += [f"{low} to {high}" for low, high in zip(edges, edges[1:], strict=False)]
    labels += [f"{edges[-1]} and above"]
    buckets = [{"bucket": label, "n": 0, "n_correct": 0} for label in labels]
    for row in outputs:
        answer = gold[row["receipt_id"]]
        for line in row["line_items"]:
            index = sum(line["confidence"] >= edge for edge in edges)
            buckets[index]["n"] += 1
            buckets[index]["n_correct"] += line["category"] == answer.categories[line["line_id"]]
    return buckets


def retrieval_recall(gold: dict[str, Gold], outputs: list[dict]) -> float | None:
    """The share of expected exceptions whose rule was retrieved for that receipt. None when
    the rows carry no retrieval (the keyword baseline) or nothing is expected."""
    expected = found = 0
    for row in outputs:
        if "retrieved_rules" not in row:
            return None
        retrieved = {r["rule_id"] for r in row["retrieved_rules"]}
        for exception in gold[row["receipt_id"]].exceptions:
            expected += 1
            found += exception.rule_id in retrieved
    return found / expected if expected else None


def _mismatch(row: dict, answer: Gold) -> dict | None:
    """What differs between a row and its answer, or None when nothing does."""
    exceptions, signals = _raised(row)
    expected = {e.rule_id: sorted(e.line_ids) for e in answer.exceptions}
    wrong_categories = [
        {"line_id": line["line_id"], "expected": answer.categories[line["line_id"]], "got": line["category"]}
        for line in row["line_items"]
        if line["category"] != answer.categories[line["line_id"]]
    ]
    difference = {
        "receipt_id": row["receipt_id"],
        "expected_disposition": answer.disposition,
        "disposition": row["disposition"],
        "missing_exceptions": sorted(set(expected) - set(exceptions)),
        "unexpected_exceptions": sorted(set(exceptions) - set(expected)),
        "wrong_lines": sorted(r for r in set(expected) & set(exceptions) if expected[r] != exceptions[r]),
        "missing_signals": sorted(set(answer.signals) - signals),
        "unexpected_signals": sorted(signals - set(answer.signals)),
        "wrong_categories": wrong_categories,
    }
    differs = difference["disposition"] != difference["expected_disposition"] or any(
        difference[key] for key in list(difference)[3:]
    )
    return difference if differs else None


def evaluate_outputs(outputs: list[dict], gold: dict[str, Gold], scope: Collection[str]) -> dict:
    """Every measure for the rows whose receipt is in ``scope``."""
    rows = [row for row in outputs if row["receipt_id"] in scope]
    gold_categories, pred_categories, gold_restricted, pred_restricted = [], [], [], []
    for row in rows:
        answer = gold[row["receipt_id"]]
        for line in row["line_items"]:
            gold_categories.append(answer.categories[line["line_id"]])
            pred_categories.append(line["category"])
            gold_restricted.append(answer.restricted[line["line_id"]])
            pred_restricted.append(line["restricted"])
    gold_disp = {row["receipt_id"]: gold[row["receipt_id"]].disposition for row in rows}
    pred_disp = {row["receipt_id"]: row["disposition"] for row in rows}
    rules = per_rule(gold, rows)
    correct_items = sum(g == p for g, p in zip(gold_categories, pred_categories, strict=True))
    return {
        "n_receipts": len(rows),
        "n_items": len(gold_categories),
        "macro_f1": macro_f1(gold_categories, pred_categories),
        "restricted_f1": restricted_f1(gold_restricted, pred_restricted),
        "categories_correct": correct_items,
        "confusion": confusion(list(gold_disp.values()), [pred_disp[r] for r in gold_disp]),
        "dispositions_correct": sum(pred_disp[r] == g for r, g in gold_disp.items()),
        "false_positives": {
            "count": false_positives(gold_disp, pred_disp),
            "of": sum(g == "pass" for g in gold_disp.values()),
        },
        "missed_violations": {
            "count": missed_violations(gold_disp, pred_disp),
            "of": sum(g == "flag" for g in gold_disp.values()),
        },
        "exceptions": {
            "expected": sum(len(gold[row["receipt_id"]].exceptions) for row in rows),
            "raised": sum(len(row.get("exceptions", [])) for row in rows),
            "matched": sum(
                len({e.rule_id for e in gold[row["receipt_id"]].exceptions} & set(_raised(row)[0]))
                for row in rows
            ),
        },
        "evidence_exactness": evidence_exactness(gold, rows),
        "retrieval_recall": retrieval_recall(gold, rows),
        "per_rule": rules,
        "calibration": calibration(gold, rows),
        "mismatches": [m for row in rows if (m := _mismatch(row, gold[row["receipt_id"]])) is not None],
    }
