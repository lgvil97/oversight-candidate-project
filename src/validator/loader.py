"""Reads receipts for the pipeline, without their answers."""

import json
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError

from validator.models import Receipt

# The correct answers. They are for evaluation only and never reach a Receipt.
_ANSWER_FIELDS = ("labels", "notes")
_LINE_ANSWER_FIELDS = ("labels",)


def load_receipts(path: Path) -> list[Receipt]:
    """Load one receipt per line, dropping the answer fields.

    Numbers with a decimal point are parsed straight into ``Decimal``, so no amount passes
    through binary floating point. A line that is not a receipt raises ``ValueError`` naming
    the file and the line number.
    """
    receipts = []
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            where = f"{path.name} line {number}"
            try:
                record = json.loads(line, parse_float=Decimal)
            except json.JSONDecodeError as error:
                raise ValueError(f"{where}: not valid JSON: {error.msg}") from error
            if not isinstance(record, dict):
                raise ValueError(f"{where}: not a valid receipt: expected a JSON object")
            for field in _ANSWER_FIELDS:
                record.pop(field, None)
            for item in record.get("line_items") or []:
                if isinstance(item, dict):
                    for field in _LINE_ANSWER_FIELDS:
                        item.pop(field, None)
            try:
                receipts.append(Receipt.model_validate(record))
            except ValidationError as error:
                problems = "; ".join(
                    f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()[:5]
                )
                raise ValueError(f"{where}: not a valid receipt: {problems}") from error
    return receipts
