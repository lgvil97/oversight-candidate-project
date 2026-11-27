"""The answers (labels, notes) must never reach the validator package."""

import ast
from pathlib import Path

from evaluation.gold import IN_SCOPE_EXCLUDED
from validator.models import LineItem, Receipt

VALIDATOR_DIR = Path(__file__).resolve().parent.parent / "src" / "validator"


def test_receipt_types_have_no_answer_fields():
    assert not {"labels", "notes"} & set(Receipt.model_fields)
    assert "labels" not in LineItem.model_fields


def test_validator_never_imports_evaluation():
    sources = sorted(VALIDATOR_DIR.rglob("*.py"))
    assert sources, "no validator sources found"
    offenders = []
    for source in sources:
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(name.split(".")[0] == "evaluation" for name in names):
                offenders.append(f"{source.relative_to(VALIDATOR_DIR)}:{node.lineno}")
    assert not offenders, f"validator imports evaluation: {offenders}"


def test_gold_has_28_in_scope(gold):
    assert len([g for g in gold if g not in IN_SCOPE_EXCLUDED]) == 28
