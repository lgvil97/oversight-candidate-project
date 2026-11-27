"""Command line: ``python -m validator <command>``."""

import argparse
import sys
from collections import Counter
from pathlib import Path

from validator.llm import BudgetExceeded, CacheMiss, LLMClient, MissingKey, spend_report

_REPO_ROOT = Path(__file__).resolve().parents[2]
RECEIPTS_PATH = _REPO_ROOT / "data" / "receipts.jsonl"
RESULTS_PATH = _REPO_ROOT / "outputs" / "results.jsonl"


def _run(args: argparse.Namespace) -> None:
    from validator.classifier import DirectClassifier
    from validator.engine.catalogue import load_policy
    from validator.loader import load_receipts
    from validator.pipeline import run_to_file

    policy = load_policy()
    llm = LLMClient(offline=args.offline)
    spent_before = llm.spent_usd()
    try:
        receipts = load_receipts(RECEIPTS_PATH)
    except ValueError as error:
        sys.exit(f"Run stopped before any receipt was evaluated: {error}")
    try:
        rows = run_to_file(
            receipts,
            RESULTS_PATH,
            llm=llm,
            policy=policy,
            classifier=DirectClassifier(llm, policy),
        )
    except (BudgetExceeded, CacheMiss, MissingKey) as error:
        sys.exit(f"Run stopped, and {RESULTS_PATH.name} was left as it was: {error}")
    counts = Counter(row["disposition"] for row in rows)
    print(f"{len(rows)} receipts written to {RESULTS_PATH.relative_to(_REPO_ROOT)}")
    print(f"  flag {counts['flag']}, review {counts['review']}, pass {counts['pass']}")
    print(f"  model spend in this run: ${llm.spent_usd() - spent_before:.6f}")


def _spend(args: argparse.Namespace) -> None:
    report = spend_report(check_remote=args.remote)
    print(f"Model spend recorded in the ledger ({report['calls']} paid calls)")
    for purpose, amount in report["by_purpose"].items():
        print(f"  {purpose:<28} ${amount:.6f}")
    print(f"  {'total':<28} ${report['total_usd']:.6f}  of a ${report['budget_usd']} budget")
    print(f"  tokens in / out: {report['tokens_in']} / {report['tokens_out']}")
    if args.remote:
        print(f"Key usage reported by OpenRouter: ${report['remote_usage_usd']}")
        print(f"  since the recorded baseline:  ${report['remote_delta_usd']:.6f}")
        print(f"  minus the ledger total:       ${report['difference_usd']:.6f}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m validator", description="Expense policy validator")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "run", help="run the pipeline on data/receipts.jsonl and write outputs/results.jsonl"
    )
    run.add_argument(
        "--offline", action="store_true", help="use cached model responses only; a miss is an error"
    )
    run.set_defaults(run=_run)
    spend = commands.add_parser("spend", help="print model spend by purpose from the ledger")
    spend.add_argument(
        "--remote", action="store_true", help="also compare with the key's usage on OpenRouter"
    )
    spend.set_defaults(run=_spend)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
