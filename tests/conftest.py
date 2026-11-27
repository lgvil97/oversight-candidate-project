"""Shared fixtures. Tests need no network and no API key."""

from pathlib import Path

import pytest

from evaluation.gold import Gold, load_gold
from validator.engine.catalogue import Policy, load_policy
from validator.loader import load_receipts
from validator.models import Receipt

REPO_ROOT = Path(__file__).resolve().parent.parent
RECEIPTS_PATH = REPO_ROOT / "data" / "receipts.jsonl"


@pytest.fixture(scope="session")
def receipts() -> list[Receipt]:
    return load_receipts(RECEIPTS_PATH)


@pytest.fixture(scope="session")
def gold() -> dict[str, Gold]:
    return load_gold(RECEIPTS_PATH)


@pytest.fixture(scope="session")
def policy() -> Policy:
    return load_policy()
