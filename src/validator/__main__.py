"""Command line: ``python -m validator <command>``."""

import argparse

from validator.llm import spend_report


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
    spend = commands.add_parser("spend", help="print model spend by purpose from the ledger")
    spend.add_argument(
        "--remote", action="store_true", help="also compare with the key's usage on OpenRouter"
    )
    spend.set_defaults(run=_spend)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
