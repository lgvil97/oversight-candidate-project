"""Repeated runs of the classifier variants.

    uv run --extra experiments python -m experiments.run --variants A,B --repetitions 5

For each variant and repetition: run the whole pipeline with that classifier, evaluate it on
the 28 in-scope receipts, and log one MLflow run. The model has no temperature setting, so one
run is not exactly repeatable; each variant is therefore run several times and reported as a
mean and a range. The largest run-to-run range of a metric is its noise floor, and a gap
between two variants that is not larger than the noise floor is reported as no difference.

``--offline`` rebuilds everything from the committed cache at no cost.
"""

import argparse
import inspect
import json
from collections.abc import Callable, Collection, Sequence
from decimal import Decimal
from pathlib import Path

from evaluation.gold import IN_SCOPE_EXCLUDED, Gold, load_gold
from evaluation.metrics import evaluate_outputs
from validator.classifier import Classifier, DirectClassifier, render_messages
from validator.engine.catalogue import Policy, load_policy
from validator.llm import InvalidResponse, LLMClient
from validator.loader import load_receipts
from validator.models import Receipt
from validator.pipeline import run_pipeline

_REPO_ROOT = Path(__file__).resolve().parents[1]
RECEIPTS_PATH = _REPO_ROOT / "data" / "receipts.jsonl"
EXPERIMENTS_PATH = _REPO_ROOT / "outputs" / "experiments.json"

HIGHER_IS_BETTER = ("macro_f1", "restricted_f1", "categories_correct", "dispositions_correct")
LOWER_IS_BETTER = ("false_positives", "missed_violations")
METRICS = HIGHER_IS_BETTER + LOWER_IS_BETTER

ClassifierFactory = Callable[[LLMClient, Policy], Classifier]


def _variant_a(llm, policy) -> Classifier:
    return DirectClassifier(llm, policy, purpose="experiment:A")


def _variant_b(llm, policy) -> Classifier:
    from experiments.dspy_classifier import DspyClassifier

    return DspyClassifier(llm, policy)


VARIANTS: dict[str, tuple[str, ClassifierFactory]] = {
    "A": ("hand-written prompt, direct call", _variant_a),
    "B": ("DSPy Predict from a typed signature, zero-shot", _variant_b),
}


class Meter:
    """Counts what the experiment's classifier calls cost, and passes everything else through.

    A cached answer counts with the tokens and cost it had when it was made, so a rebuild from
    the cache reports the same figures as the paid run. An unusable answer is counted in
    ``invalid_answers``; its cost is in the spend ledger, not here, because it is not cached.
    """

    def __init__(self, llm: LLMClient):
        self._llm = llm
        self.calls = self.tokens_in = self.tokens_out = self.invalid_answers = 0
        self.cost_usd = Decimal(0)

    def complete_json(self, **arguments):
        counted = str(arguments.get("purpose", "")).startswith("experiment:")
        try:
            result = self._llm.complete_json(**arguments)
        except InvalidResponse:
            self.invalid_answers += counted
            raise
        if counted:
            self.calls += 1
            self.tokens_in += result.tokens_in
            self.tokens_out += result.tokens_out
            self.cost_usd += result.cost_usd
        return result

    def __getattr__(self, name):
        return getattr(self._llm, name)


def run_variant(
    variant: str,
    make_classifier: ClassifierFactory,
    repetitions: int,
    *,
    llm: LLMClient,
    policy: Policy,
    receipts: Sequence[Receipt],
    gold: dict[str, Gold],
    scope: Collection[str],
    on_run: Callable[[str, int, dict, list[dict], dict], None] | None = None,
) -> list[dict]:
    """One entry per repetition: the headline metrics, the calls, tokens and cost."""
    runs = []
    for repetition in range(repetitions):
        meter = Meter(llm)
        rows = run_pipeline(
            receipts,
            llm=meter,
            policy=policy,
            classifier=make_classifier(meter, policy),
            repetition=repetition,
        )
        evaluation = evaluate_outputs(rows, gold, scope)
        run = {
            "repetition": repetition,
            "metrics": {
                "macro_f1": evaluation["macro_f1"],
                "restricted_f1": evaluation["restricted_f1"],
                "categories_correct": evaluation["categories_correct"],
                "dispositions_correct": evaluation["dispositions_correct"],
                "false_positives": evaluation["false_positives"]["count"],
                "missed_violations": evaluation["missed_violations"]["count"],
            },
            "calls": meter.calls,
            "tokens_in": meter.tokens_in,
            "tokens_out": meter.tokens_out,
            "cost_usd": float(meter.cost_usd),
            "invalid_answers": meter.invalid_answers,
            # Lines the code guards could not use and sent to EXC-03 (confidence 0).
            "items_left_uncertain": sum(
                line["confidence"] == 0
                for row in rows
                if row["receipt_id"] in scope
                for line in row["line_items"]
            ),
        }
        runs.append(run)
        if on_run is not None:
            on_run(variant, repetition, run, rows, evaluation)
    return runs


def _spread(values: Sequence[float]) -> dict:
    return {
        "mean": sum(values) / len(values),
        "min": min(values),
        "max": max(values),
        "range": max(values) - min(values),
        "values": list(values),
    }


def summarise(per_variant: dict[str, list[dict]], metrics: Sequence[str] = METRICS) -> dict:
    """Mean, minimum, maximum and range of every metric per variant, and the noise floor."""
    variants = {}
    for variant, runs in per_variant.items():
        variants[variant] = {
            "repetitions": len(runs),
            "metrics": {metric: _spread([run["metrics"][metric] for run in runs]) for metric in metrics},
            "calls": _spread([run["calls"] for run in runs]),
            "tokens_in": _spread([run["tokens_in"] for run in runs]),
            "tokens_out": _spread([run["tokens_out"] for run in runs]),
            "cost_usd": _spread([run["cost_usd"] for run in runs]),
            "invalid_answers": sum(run["invalid_answers"] for run in runs),
            "items_left_uncertain": sum(run["items_left_uncertain"] for run in runs),
        }
    noise_floor = {
        metric: max(figures["metrics"][metric]["range"] for figures in variants.values())
        for metric in metrics
    }
    return {"variants": variants, "noise_floor": noise_floor}


def compare(summary: dict, first: str, second: str) -> dict:
    """Per metric: the gap between the two variants' means against the noise floor."""
    comparison = {}
    for metric, noise in summary["noise_floor"].items():
        a = summary["variants"][first]["metrics"][metric]["mean"]
        b = summary["variants"][second]["metrics"][metric]["mean"]
        gap = abs(a - b)
        if gap <= noise:
            verdict = "no difference"
        else:
            first_is_better = (a > b) if metric in HIGHER_IS_BETTER else (a < b)
            verdict = f"{first if first_is_better else second} better"
        comparison[metric] = {"gap": gap, "noise_floor": noise, "verdict": verdict}
    return comparison


def _code_lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip() and not line.strip().startswith("#"))


def lines_specific_to_each_variant() -> dict[str, int]:
    """Lines written for one variant only. The view, the answer schema and the guards are shared."""
    from experiments import dspy_classifier, dspy_lm

    prompt = Path(inspect.getfile(DirectClassifier)).parent / "prompts" / "classifier_v1.md"
    return {
        "A": _code_lines(prompt.read_text(encoding="utf-8"))
        + _code_lines(inspect.getsource(DirectClassifier))
        + _code_lines(inspect.getsource(render_messages)),
        "B": _code_lines(inspect.getsource(dspy_lm)) + _code_lines(inspect.getsource(dspy_classifier)),
    }


def build(variants: Sequence[str], repetitions: int, *, llm: LLMClient, tracker=None) -> dict:
    """Run the variants and return the summary that is written to outputs/experiments.json."""
    receipts, gold, policy = load_receipts(RECEIPTS_PATH), load_gold(RECEIPTS_PATH), load_policy()
    scope = set(gold) - IN_SCOPE_EXCLUDED

    per_variant, prompt_versions = {}, {}
    for variant in variants:
        _, factory = VARIANTS[variant]
        prompt_versions[variant] = factory(llm, policy).prompt_version

        def log(name, repetition, run, rows, evaluation, version=prompt_versions[variant]):
            if tracker is not None:
                params = {
                    "model": llm.default_model,
                    "prompt_version": version,
                    "policy_version": policy.version,
                }
                tracker.log_run(name, repetition, params, run, rows, evaluation["confusion"])

        per_variant[variant] = run_variant(
            variant,
            factory,
            repetitions,
            llm=llm,
            policy=policy,
            receipts=receipts,
            gold=gold,
            scope=scope,
            on_run=log,
        )

    summary = summarise(per_variant)
    comparisons = {
        f"A vs {other}": compare(summary, "A", other)
        for other in variants
        if other != "A" and "A" in variants
    }

    def beats_a(comparison: dict) -> bool:
        verdicts = [result["verdict"] for result in comparison.values()]
        other_wins = any(v.endswith("better") and v != "A better" for v in verdicts)
        return other_wins and "A better" not in verdicts

    winners = [name.removeprefix("A vs ") for name, comparison in comparisons.items() if beats_a(comparison)]
    return {
        "model": llm.default_model,
        "receipts_in_scope": len(scope),
        "repetitions": repetitions,
        "variant_descriptions": {variant: VARIANTS[variant][0] for variant in variants},
        "prompt_versions": prompt_versions,
        "policy_version": policy.version,
        **summary,
        "runs": per_variant,
        "comparisons": comparisons,
        "ships": {
            "variant": winners[0] if winners else "A",
            "rule": "A, unless another variant beats it on a metric by more than the noise floor "
            "and loses on none",
        },
        "lines_specific_to_each_variant": lines_specific_to_each_variant(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Repeated runs of the classifier variants")
    parser.add_argument("--variants", default="A,B", help="comma-separated: " + ", ".join(VARIANTS))
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--offline", action="store_true", help="use cached model responses only")
    parser.add_argument("--no-mlflow", action="store_true", help="do not log runs to the MLflow server")
    args = parser.parse_args()
    variants = [name.strip() for name in args.variants.split(",") if name.strip()]
    unknown = [name for name in variants if name not in VARIANTS]
    if unknown:
        parser.error(f"unknown variants: {', '.join(unknown)}")

    tracker = None
    if not args.no_mlflow:
        from experiments.tracking import Tracker

        tracker = Tracker()

    llm = LLMClient(offline=args.offline)
    spent_before = llm.spent_usd()
    result = build(variants, args.repetitions, llm=llm, tracker=tracker)
    EXPERIMENTS_PATH.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    for variant, figures in result["variants"].items():
        f1, right = figures["metrics"]["macro_f1"], figures["metrics"]["dispositions_correct"]
        print(
            f"{variant}: macro F1 {f1['mean']:.3f} [{f1['min']:.3f}, {f1['max']:.3f}]  "
            f"dispositions {right['mean']:.1f} of {result['receipts_in_scope']} "
            f"[{right['min']}, {right['max']}]  "
            f"cost per run ${figures['cost_usd']['mean']:.4f}"
        )
    for name, comparison in result["comparisons"].items():
        verdicts = ", ".join(f"{metric}: {r['verdict']}" for metric, r in comparison.items())
        print(f"{name}: {verdicts}")
    print(f"ships: {result['ships']['variant']}; new spend ${llm.spent_usd() - spent_before:.6f}")
    print(f"written: {EXPERIMENTS_PATH.relative_to(_REPO_ROOT)}")


if __name__ == "__main__":
    main()
