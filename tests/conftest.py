"""Shared fixtures. Tests need no network and no API key."""

from pathlib import Path

import pytest
from factories import gold_cases as build_gold_cases

from evaluation.gold import Gold, load_gold, load_recipients
from validator.engine.catalogue import Policy, load_policy
from validator.engine.engine import EngineResult, evaluate_batch
from validator.engine.facts import Case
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


@pytest.fixture(scope="session")
def gold_cases(receipts, gold) -> list[Case]:
    """All 32 receipts as a perfect classifier would hand them to the engine."""
    return build_gold_cases(receipts, gold, load_recipients())


@pytest.fixture(scope="session")
def gold_results(gold_cases, policy) -> dict[str, EngineResult]:
    return evaluate_batch(gold_cases, policy)


@pytest.fixture(scope="session")
def gold_case(gold_cases, gold_results):
    """Look up one receipt's (Case, EngineResult) by receipt ID."""
    by_id = {case.receipt.receipt_id: case for case in gold_cases}
    return lambda receipt_id: (by_id[receipt_id], gold_results[receipt_id])


@pytest.fixture(autouse=True)
def _no_real_key(monkeypatch, tmp_path_factory):
    """Tests need no network and no key: hide the real key and the real .env from every test."""
    import validator.llm as llm

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(llm, "ENV_FILE", tmp_path_factory.getbasetemp() / "no-such.env")


@pytest.fixture
def fake_transport():
    from llm_fakes import FakeTransport

    return FakeTransport()


@pytest.fixture
def fake_llm(tmp_path, fake_transport):
    """A model client whose HTTP call is a stand-in; cache and ledger live in a temp folder."""
    from llm_fakes import write_config

    from validator.llm import LLMClient

    return LLMClient(write_config(tmp_path), transport=fake_transport)


@pytest.fixture(scope="session")
def metrics() -> dict:
    """A fresh evaluation, built offline from the committed cache and outputs."""
    from evaluation.run import build_metrics

    return build_metrics()
