"""The correct answers, loaded separately from the receipts the pipeline sees."""

import json
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from validator.engine.facts import Case
from validator.models import ClassifiedItem, Receipt, Recipient

# Recipients read by hand from the line text of RCP-018 and RCP-022. The answers do not record
# them, and the engine needs them to be fed the correct inputs.
RECIPIENTS_PATH = Path(__file__).parent / "recipients.json"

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


def load_recipients(path: Path = RECIPIENTS_PATH) -> dict[str, dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def gold_cases(receipts: list[Receipt], gold: dict[str, Gold], recipients: dict[str, dict]) -> list[Case]:
    """Every receipt with the correct categories at confidence 1, as a perfect classifier
    would return them. ``recipients`` maps a line ID to the recipient read from its text."""
    cases = []
    for receipt in receipts:
        answer = gold[receipt.receipt_id]
        items = tuple(
            ClassifiedItem(
                line_id=line.line_id,
                category=answer.categories[line.line_id],
                restricted=answer.restricted[line.line_id],
                confidence=Decimal("1"),
                description_en=line.description_raw,
                recipient=Recipient(**recipients[line.line_id]) if line.line_id in recipients else None,
                rationale="correct category from the answers",
            )
            for line in receipt.line_items
        )
        cases.append(Case(receipt=receipt, items=items))
    return cases
