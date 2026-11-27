"""The correct answers, loaded separately from the receipts the pipeline sees."""

import json
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict

# The four timing receipts: one TIME-03 split pair and two timing signals. They are reported
# separately; headline metrics cover the other 28.
IN_SCOPE_EXCLUDED = frozenset({"RCP-020", "RCP-021", "RCP-029", "RCP-030"})


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GoldException(_Frozen):
    rule_id: str
    policy_doc: str
    severity: str
    line_ids: tuple[str, ...]
    reason: str


class Gold(_Frozen):
    receipt_id: str
    categories: dict[str, str]  # line_id -> category
    restricted: dict[str, bool]  # line_id -> restricted
    exceptions: tuple[GoldException, ...]
    signals: tuple[str, ...]  # rule IDs
    disposition: str
    notes: str


def load_gold(path: Path) -> dict[str, Gold]:
    """Load the answer for every receipt, keyed by receipt ID."""
    gold = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = json.loads(line, parse_float=Decimal)
            labels = record["labels"]
            items = record["line_items"]
            gold[record["receipt_id"]] = Gold(
                receipt_id=record["receipt_id"],
                categories={i["line_id"]: i["labels"]["category"] for i in items},
                restricted={i["line_id"]: i["labels"]["restricted"] for i in items},
                exceptions=tuple(GoldException.model_validate(e) for e in labels["expected_exceptions"]),
                signals=tuple(s["rule_id"] for s in labels["review_signals"]),
                disposition=labels["disposition"],
                notes=record["notes"],
            )
    return gold
