"""Reads receipts for the pipeline, without their answers."""

import json
from decimal import Decimal
from pathlib import Path

from validator.models import Receipt

# The correct answers. They are for evaluation only and never reach a Receipt.
_ANSWER_FIELDS = ("labels", "notes")
_LINE_ANSWER_FIELDS = ("labels",)


def load_receipts(path: Path) -> list[Receipt]:
    """Load one receipt per line, dropping the answer fields.

    Numbers with a decimal point are parsed straight into ``Decimal``, so no amount passes
    through binary floating point.
    """
    receipts = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = json.loads(line, parse_float=Decimal)
            for field in _ANSWER_FIELDS:
                record.pop(field, None)
            for item in record.get("line_items", []):
                for field in _LINE_ANSWER_FIELDS:
                    item.pop(field, None)
            receipts.append(Receipt.model_validate(record))
    return receipts
