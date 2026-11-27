"""Viewer for the validator's committed outputs.

    uv run streamlit run viewer/app.py

Three views: the receipt list with the system's disposition beside the correct one, one
receipt in detail with its decision trace and the correct answer alongside, and the metrics.
It reads committed files only and makes no model call.
"""

import json
from pathlib import Path

import streamlit as st

from evaluation.gold import IN_SCOPE_EXCLUDED, load_gold
from validator.engine.catalogue import load_policy
from validator.loader import load_receipts

ROOT = Path(__file__).resolve().parent.parent
RECEIPTS = ROOT / "data" / "receipts.jsonl"
RESULTS = ROOT / "outputs" / "results.jsonl"
METRICS = ROOT / "outputs" / "metrics.json"
HISTORY = ROOT / "outputs" / "run_history.jsonl"
EXPERIMENTS = ROOT / "outputs" / "experiments.json"

CONFIGURATION_NAMES = {
    "keyword_only": "Keyword categories, keyword disposition",
    "keyword_engine": "Keyword categories, policy engine",
    "model_engine": "Model categories, policy engine",
    "gold_engine": "Correct categories, policy engine",
}
OUTCOME_LABELS = {
    "VIOLATED": "exception",
    "SIGNAL": "review signal",
    "UNDETERMINED": "could not be decided",
    "WAIVED": "waived by an approval",
    "SATISFIED": "satisfied",
    "NOT_APPLICABLE": "not applicable",
}


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@st.cache_data
def load_everything():
    receipts = {receipt.receipt_id: receipt for receipt in load_receipts(RECEIPTS)}
    results = {row["receipt_id"]: row for row in read_jsonl(RESULTS)}
    return receipts, results, load_gold(RECEIPTS)


@st.cache_data
def rule_documents() -> dict[str, str]:
    return {rule_id: spec.doc for rule_id, spec in load_policy().rules.items()}


def table(rows: list[dict]) -> None:
    """A table tall enough to show every row: these are small, and scrolling hides receipts."""
    st.dataframe(rows, hide_index=True, width="stretch", height=36 * (len(rows) + 1) + 3)


def share(count: int, total: int) -> str:
    return f"{count} of {total}"


# --------------------------------------------------------------------------- receipts


def receipts_view(receipts, results, gold) -> None:
    st.title("Receipts")
    scope = st.sidebar.radio("Scope", ["All 32 receipts", "28 in scope"])
    receipt_ids = [r for r in receipts if scope == "All 32 receipts" or r not in IN_SCOPE_EXCLUDED]
    rows = []
    for receipt_id in receipt_ids:
        receipt, row, answer = receipts[receipt_id], results[receipt_id], gold[receipt_id]
        expected = sorted(e.rule_id for e in answer.exceptions)
        raised = sorted(e["rule_id"] for e in row["exceptions"])
        signals = sorted(s["rule_id"] for s in row["review_signals"])
        same = (
            row["disposition"] == answer.disposition
            and raised == expected
            and signals == sorted(answer.signals)
        )
        rows.append(
            {
                "Receipt": receipt_id,
                "Merchant": receipt.merchant_name,
                "Declared as": receipt.submitted_expense_type,
                "System": row["disposition"],
                "Correct": answer.disposition,
                "Match": "yes" if same else "NO",
                "Exceptions raised": ", ".join(raised),
                "Review signals": ", ".join(signals),
            }
        )
    mismatches = sum(row["Match"] == "NO" for row in rows)
    st.caption(
        f"{len(rows)} receipts. {mismatches} differ from the correct answer in disposition, "
        "exceptions or signals. "
        "The four timing receipts (RCP-020, 021, 029, 030) are outside the 28 in scope."
    )
    table(rows)


# --------------------------------------------------------------------------- detail


def detail_view(receipts, results, gold) -> None:
    receipt_id = st.sidebar.selectbox("Receipt", list(receipts))
    receipt, row, answer = receipts[receipt_id], results[receipt_id], gold[receipt_id]
    documents = rule_documents()

    st.markdown(f"# {receipt_id}: {receipt.merchant_name}")
    facts = {
        "Declared as": receipt.submitted_expense_type,
        "Merchant category": f"{receipt.mcc} ({receipt.mcc_description})",
        "Date and time": str(receipt.transaction_datetime),
        "Total": f"{receipt.total_amount} {receipt.currency} (USD {receipt.total_amount_usd})",
        "Employee": f"{receipt.employee_id}, {receipt.employee_country}, {receipt.entity}",
        "Attendees": receipt.attendee_count if receipt.attendee_count is not None else "not recorded",
        "Trip": f"{receipt.trip_id}, {receipt.trip_nights} nights" if receipt.trip_id else "none",
        "Approval reference": receipt.pre_approval_ref or "none",
        "Itemized": "yes" if receipt.itemized else "no",
    }
    table([{"Field": name, "Value": str(value)} for name, value in facts.items()])

    system, correct = st.columns(2)
    with system:
        st.markdown(f"## System: {row['disposition']}")
        if not row["exceptions"]:
            st.markdown("No exceptions.")
        for exception in row["exceptions"]:
            lines = ", ".join(exception["line_ids"]) or "the receipt as a whole"
            st.markdown(
                f"**{exception['rule_id']}** ({exception['severity']}) on {lines}\n\n"
                f"{exception['explanation']}\n\n"
                f"> {exception['evidence']}\n>\n> *{exception['policy_doc']}*"
            )
        for signal in row["review_signals"]:
            source = documents[signal["rule_id"]]
            st.markdown(f"**{signal['rule_id']}** (review signal, {source})\n\n{signal['reason']}")
    with correct:
        st.markdown(f"## Correct answer: {answer.disposition}")
        if not answer.exceptions:
            st.markdown("No exceptions.")
        for expected in answer.exceptions:
            lines = ", ".join(expected.line_ids) or "the receipt as a whole"
            st.markdown(f"**{expected.rule_id}** ({expected.severity}) on {lines}\n\n{expected.reason}")
        for rule_id in answer.signals:
            st.markdown(f"**{rule_id}** (review signal)")
        st.markdown(f"**Why:** {answer.notes}")

    st.markdown("## Line items")
    amounts = {line.line_id: line for line in receipt.line_items}
    table(
        [
            {
                "Line": line["line_id"],
                "Text": line["description_raw"],
                "In English": line["description_en"]
                if line["description_en"] != line["description_raw"]
                else "",
                "Amount (USD)": str(amounts[line["line_id"]].amount_usd),
                "Category": line["category"],
                "Correct category": answer.categories[line["line_id"]],
                "Restricted": "yes" if line["restricted"] else "no",
                "Confidence": line["confidence"],
                "Recipient": f"{line['recipient']['name']} ({line['recipient']['type']})"
                if line["recipient"]
                else "",
                "Why": line["rationale"],
            }
            for line in row["line_items"]
        ]
    )

    st.markdown("## Decision trace")
    st.caption(
        "One decision per rule the retriever selected. Rules that stand down say which rule governs instead."
    )
    table(
        [
            {
                "Rule": decision["rule_id"],
                "Outcome": OUTCOME_LABELS[decision["outcome"]],
                "Severity": decision["severity"] or "",
                "Lines": ", ".join(decision["line_ids"]),
                "Because": decision["because"],
            }
            for decision in row["trace"]
        ]
    )
    with st.expander("Rules retrieved for this receipt, and why"):
        table(
            [{"Rule": rule["rule_id"], "Retrieved because": rule["why"]} for rule in row["retrieved_rules"]]
        )
    st.caption(
        f"Model {row['model']}, prompt {row['prompt_version']}, policy version {row['policy_version'][:12]}."
    )


# --------------------------------------------------------------------------- metrics


def configuration_row(name: str, metrics: dict) -> dict:
    fp, missed = metrics["false_positives"], metrics["missed_violations"]
    return {
        "Configuration": CONFIGURATION_NAMES[name],
        "Macro F1": round(metrics["macro_f1"], 3),
        "Restricted F1": round(metrics["restricted_f1"], 3),
        "Categories correct": share(metrics["categories_correct"], metrics["n_items"]),
        "Dispositions correct": share(metrics["dispositions_correct"], metrics["n_receipts"]),
        "False positives (clean receipts)": share(fp["count"], fp["of"]),
        "Missed violations (flag receipts)": share(missed["count"], missed["of"]),
    }


def metrics_view() -> None:
    st.title("Metrics")
    metrics = json.loads(METRICS.read_text(encoding="utf-8"))
    st.caption(
        f"On the {metrics['scope']['receipts_in_scope']} in-scope receipts. Model {metrics['model']}, "
        f"prompt {metrics['prompt_version']}. The sample is small and the answers were visible during "
        "development: read these as a check that the system works, not as an estimate of accuracy "
        "on new receipts."
    )
    st.markdown("## The four configurations")
    table([configuration_row(name, m) for name, m in metrics["configurations"].items()])

    chosen = st.selectbox(
        "Configuration to look at in detail",
        list(metrics["configurations"]),
        index=2,
        format_func=CONFIGURATION_NAMES.get,
    )
    detail = metrics["configurations"][chosen]

    st.markdown("## Disposition confusion matrix")
    st.caption("Rows are the correct disposition; columns are what the system gave.")
    table(
        [
            {"Correct": correct, **{f"System: {given}": count for given, count in row.items()}}
            for correct, row in detail["confusion"].items()
        ]
    )

    st.markdown("## Per rule")
    exceptions = detail["exceptions"]
    exactness = detail["evidence_exactness"]
    recall = detail["retrieval_recall"]
    st.caption(
        f"{exceptions['matched']} of {exceptions['expected']} expected exceptions raised; "
        f"{exceptions['raised']} raised in total. "
        + (
            f"Matched exceptions citing exactly the right lines: {exactness:.0%}. "
            if exactness is not None
            else ""
        )
        + (f"Expected exceptions whose rule was retrieved: {recall:.0%}." if recall is not None else "")
    )
    table(
        [
            {
                "Rule": rule_id,
                "Expected": figures["expected"],
                "Raised": figures["raised"],
                "Matched": figures["matched"],
                "Precision": "n/a" if figures["precision"] is None else round(figures["precision"], 2),
                "Recall": "n/a" if figures["recall"] is None else round(figures["recall"], 2),
            }
            for rule_id, figures in detail["per_rule"].items()
        ]
    )

    st.markdown("## Confidence against correctness")
    table(
        [
            {"Classifier confidence": b["bucket"], "Items": b["n"], "Correct category": b["n_correct"]}
            for b in detail["calibration"]
        ]
    )

    if detail["mismatches"]:
        st.markdown("## Receipts that differ from the correct answer")
        table(
            [
                {
                    "Receipt": m["receipt_id"],
                    "Correct": m["expected_disposition"],
                    "System": m["disposition"],
                    "Missing exceptions": ", ".join(m["missing_exceptions"]),
                    "Unexpected exceptions": ", ".join(m["unexpected_exceptions"]),
                    "Wrong categories": ", ".join(
                        f"{w['line_id']}: {w['got']} (correct: {w['expected']})"
                        for w in m["wrong_categories"]
                    ),
                }
                for m in detail["mismatches"]
            ]
        )

    st.markdown("## The four timing receipts")
    timing = metrics["model_engine_timing_4"]
    st.markdown(
        f"Reported separately from the 28: {share(timing['dispositions_correct'], timing['n_receipts'])} "
        "dispositions correct (RCP-020 and RCP-021 are a split transaction; RCP-029 and RCP-030 are "
        "timing signals)."
    )

    if EXPERIMENTS.exists():
        experiment_view(json.loads(EXPERIMENTS.read_text(encoding="utf-8")))

    st.markdown("## Run history")
    table(
        [
            {
                "Time (UTC)": line["time"],
                "Model": line["model"],
                "Prompt": line["prompt_version"],
                "Macro F1": round(line["macro_f1"], 3),
                "Dispositions correct": share(line["dispositions_correct"], line["n_receipts"]),
                "False positives": line["false_positives"],
                "Missed violations": line["missed_violations"],
            }
            for line in read_jsonl(HISTORY)
        ]
    )


def experiment_view(experiment: dict) -> None:
    st.markdown("## Classifier experiment")
    st.caption(
        f"Each variant run {experiment['repetitions']} times on the {experiment['receipts_in_scope']} "
        "in-scope receipts. The model has no temperature setting, so runs differ; a gap between "
        "variants that is not larger than the run-to-run range is reported as no difference."
    )

    def spread(figures: dict, digits: int) -> str:
        return f"{figures['mean']:.{digits}f} ({figures['min']:.{digits}f} to {figures['max']:.{digits}f})"

    table(
        [
            {
                "Variant": f"{name}: {experiment['variant_descriptions'][name]}",
                "Macro F1, mean (range)": spread(figures["metrics"]["macro_f1"], 3),
                "Categories correct": spread(figures["metrics"]["categories_correct"], 1),
                "Dispositions correct": spread(figures["metrics"]["dispositions_correct"], 1),
                "False positives": spread(figures["metrics"]["false_positives"], 1),
                "Missed violations": spread(figures["metrics"]["missed_violations"], 1),
                "Tokens in per run": round(figures["tokens_in"]["mean"]),
                "Cost per run (USD)": round(figures["cost_usd"]["mean"], 4),
                "Lines left uncertain": figures["items_left_uncertain"],
            }
            for name, figures in experiment["variants"].items()
        ]
    )
    for name, comparison in experiment["comparisons"].items():
        table(
            [
                {
                    "Comparison": name,
                    "Metric": metric,
                    "Gap between means": round(result["gap"], 4),
                    "Noise floor": round(result["noise_floor"], 4),
                    "Verdict": result["verdict"],
                }
                for metric, result in comparison.items()
            ]
        )
    st.markdown(f"**Ships: variant {experiment['ships']['variant']}.** Rule: {experiment['ships']['rule']}.")


# --------------------------------------------------------------------------- app

st.set_page_config(page_title="Expense Policy Validator", layout="wide")
view = st.sidebar.radio("View", ["Receipts", "Receipt detail", "Metrics"])
all_receipts, all_results, all_gold = load_everything()
if view == "Receipts":
    receipts_view(all_receipts, all_results, all_gold)
elif view == "Receipt detail":
    detail_view(all_receipts, all_results, all_gold)
else:
    metrics_view()
