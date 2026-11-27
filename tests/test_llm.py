"""The one door to a model: allowlist, cache, budget check, call, ledger, in that order."""

import json
from decimal import Decimal

import pytest
from llm_fakes import HAIKU, MESSAGES, SCHEMA, WARM, FakeTransport, ledger_lines, write_config

from validator.llm import (
    BudgetExceeded,
    CacheMiss,
    InvalidResponse,
    LLMClient,
    MissingKey,
    ModelNotAllowed,
    spend_report,
    worst_case_cost,
)

CALL = {
    "model": HAIKU,
    "prompt_version": "v1",
    "purpose": "classifier",
    "messages": MESSAGES,
    "schema": SCHEMA,
    "max_tokens": 500,
}


@pytest.fixture
def fake():
    return FakeTransport()


@pytest.fixture
def client(tmp_path, fake):
    return LLMClient(write_config(tmp_path), transport=fake)


def prefill_ledger(root, cost: str):
    path = root / "outputs" / "spend_ledger.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"purpose": "earlier", "model": HAIKU, "cost_usd": cost}) + "\n", encoding="utf-8"
    )


def test_call_returns_parsed_json_with_tokens_and_cost(client, fake):
    result = client.complete_json(**CALL)
    assert result.data == {"ok": True}
    assert (result.model, result.tokens_in, result.tokens_out) == (HAIKU, 120, 30)
    assert result.cost_usd == Decimal("0.000123")
    assert result.cached is False
    assert len(fake.calls) == 1


def test_second_identical_call_is_cached_and_free(client, fake, tmp_path):
    first = client.complete_json(**CALL)
    second = client.complete_json(**CALL)
    assert len(fake.calls) == 1
    assert second.cached is True
    assert (second.data, second.cache_key) == (first.data, first.cache_key)
    assert len(ledger_lines(tmp_path)) == 1
    assert client.spent_usd() == Decimal("0.000123")


def test_cache_survives_a_new_client(client, fake, tmp_path):
    client.complete_json(**CALL)
    other_fake = FakeTransport()
    again = LLMClient(tmp_path / "config" / "llm.yaml", transport=other_fake).complete_json(**CALL)
    assert again.cached is True and not other_fake.calls


def test_repetition_index_gives_a_distinct_entry(client, fake):
    first = client.complete_json(**CALL)
    second = client.complete_json(**CALL, repetition=1)
    assert first.cache_key != second.cache_key
    assert len(fake.calls) == 2


@pytest.mark.parametrize(
    "change",
    [
        {"prompt_version": "v2"},
        {"max_tokens": 501},
        {"messages": [{"role": "user", "content": "other"}]},
        {"schema": {"type": "object"}},
    ],
)
def test_any_change_to_the_request_is_a_different_cache_entry(client, change):
    assert client.complete_json(**CALL).cache_key != client.complete_json(**{**CALL, **change}).cache_key


def test_cache_key_ignores_key_order_and_purpose(client, fake):
    first = client.complete_json(**CALL)
    reordered = [{"content": MESSAGES[0]["content"], "role": "user"}]
    second = client.complete_json(**{**CALL, "messages": reordered, "purpose": "experiment:B"})
    assert second.cache_key == first.cache_key and second.cached


def test_model_not_on_allowlist_is_refused(client, fake):
    with pytest.raises(ModelNotAllowed, match="openai/gpt-9"):
        client.complete_json(**{**CALL, "model": "openai/gpt-9"})
    assert not fake.calls


def test_budget_refuses_before_calling(tmp_path, fake):
    # The worst case of this small call is about $0.0003, and only $0.0001 is left.
    prefill_ledger(tmp_path, "4.9999")
    client = LLMClient(write_config(tmp_path), transport=fake)
    with pytest.raises(BudgetExceeded, match="5.00"):
        client.complete_json(**CALL)
    assert not fake.calls
    assert len(ledger_lines(tmp_path)) == 1


def test_run_cap(tmp_path):
    fake = FakeTransport(cost="0.0006")
    # Each call costs $0.0006 and could cost about $0.0003: the second would pass the run cap.
    client = LLMClient(write_config(tmp_path, run_cap_usd="0.0008"), transport=fake)
    client.complete_json(**CALL)
    with pytest.raises(BudgetExceeded, match="run"):
        client.complete_json(**CALL, repetition=1)
    assert len(fake.calls) == 1
    # A new run starts with a fresh run allowance; the total budget still counts everything.
    LLMClient(tmp_path / "config" / "llm.yaml", transport=fake).complete_json(**CALL, repetition=1)
    assert len(fake.calls) == 2


def test_worst_case_cost_uses_max_tokens():
    prices = {"input_per_mtok": Decimal("0.10"), "output_per_mtok": Decimal("0.50")}
    # 1,000,000 request bytes bound the input tokens; max_tokens bounds the output.
    assert worst_case_cost(1_000_000, 0, prices) == Decimal("0.10")
    assert worst_case_cost(0, 1_000_000, prices) == Decimal("0.50")
    assert worst_case_cost(2_000, 4_000, prices) == Decimal("0.0022")


def test_budget_check_is_on_the_worst_case_not_the_typical_cost(tmp_path, fake):
    prefill_ledger(tmp_path, "4.99")
    client = LLMClient(write_config(tmp_path), transport=fake)
    with pytest.raises(BudgetExceeded):
        client.complete_json(**{**CALL, "max_tokens": 30_000})  # worst case $0.015 with $0.01 left
    client.complete_json(**{**CALL, "max_tokens": 1_000})  # worst case $0.0005
    assert len(fake.calls) == 1


def test_offline_cache_miss_raises(tmp_path, fake):
    offline = LLMClient(write_config(tmp_path), offline=True, transport=fake)
    with pytest.raises(CacheMiss, match="offline"):
        offline.complete_json(**CALL)
    assert not fake.calls


def test_offline_cache_hit_needs_no_transport_and_no_key(tmp_path, fake):
    LLMClient(write_config(tmp_path), transport=fake).complete_json(**CALL)
    result = LLMClient(tmp_path / "config" / "llm.yaml", offline=True).complete_json(**CALL)
    assert result.cached is True and result.data == {"ok": True}
    assert result.cost_usd == Decimal("0.000123")  # what the answer cost when it was made


def test_ledger_line_fields(client, fake, tmp_path):
    result = client.complete_json(**CALL)
    (line,) = ledger_lines(tmp_path)
    assert set(line) == {"time", "purpose", "model", "tokens_in", "tokens_out", "cost_usd", "cache_key"}
    assert (line["purpose"], line["model"], line["tokens_in"], line["tokens_out"]) == (
        "classifier",
        HAIKU,
        120,
        30,
    )
    assert Decimal(line["cost_usd"]) == Decimal("0.000123")
    assert line["cache_key"] == result.cache_key


def test_cost_is_computed_from_tokens_when_the_response_reports_none(tmp_path):
    fake = FakeTransport(cost=None, tokens=(1_000, 200))
    result = LLMClient(write_config(tmp_path), transport=fake).complete_json(**CALL)
    assert result.cost_usd == Decimal("0.0002")  # 1000 x 0.10/M + 200 x 0.50/M


def test_request_shape(client, fake):
    client.complete_json(**CALL)
    (payload,) = fake.calls
    assert payload["model"] == HAIKU
    assert payload["messages"] == MESSAGES
    assert payload["max_tokens"] == 500
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["strict"] is True
    assert payload["response_format"]["json_schema"]["schema"] == SCHEMA
    assert payload["provider"] == {"data_collection": "deny", "require_parameters": True}


def test_no_temperature_sent_to_haiku_5_5(client, fake):
    client.complete_json(**CALL)
    assert "temperature" not in fake.calls[0]


def test_temperature_zero_sent_to_a_model_that_accepts_it(client, fake):
    client.complete_json(**{**CALL, "model": WARM})
    assert fake.calls[0]["temperature"] == 0


def test_cache_file_records_what_left_the_machine(client, fake, tmp_path):
    result = client.complete_json(**CALL)
    record = json.loads((tmp_path / "cache" / "llm" / f"{result.cache_key}.json").read_text(encoding="utf-8"))
    assert record["request"]["messages"] == MESSAGES
    assert record["request"]["model"] == HAIKU
    assert record["response"]["data"] == {"ok": True}
    assert record["response"]["provider"] == "Anthropic"


def test_api_key_never_written_to_cache_or_ledger(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-SENTINEL-KEY")
    LLMClient(write_config(tmp_path), transport=fake).complete_json(**CALL)
    written = [p for p in tmp_path.rglob("*") if p.is_file() and p.name != "llm.yaml"]
    assert len(written) == 2  # one cache file, one ledger
    assert all("SENTINEL" not in p.read_text(encoding="utf-8") for p in written)
    assert "SENTINEL" not in json.dumps(fake.calls)


def test_only_openrouter_key_is_read(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-SHOULD-NEVER-BE-USED")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    client = LLMClient(write_config(tmp_path))  # no transport: the real one, which needs the key
    with pytest.raises(MissingKey, match="OPENROUTER_API_KEY"):
        client.complete_json(**CALL)
    assert not ledger_lines(tmp_path)


def test_source_reads_no_other_key():
    from pathlib import Path

    source = Path(__import__("validator.llm").llm.__file__).read_text(encoding="utf-8")
    assert "ANTHROPIC_API_KEY" not in source and "OPENAI_API_KEY" not in source


def test_invalid_json_is_not_cached_but_is_paid_for(client, fake, tmp_path):
    fake.replies.append(fake.reply("not json at all"))
    with pytest.raises(InvalidResponse):
        client.complete_json(**CALL)
    assert len(ledger_lines(tmp_path)) == 1  # the call was charged
    assert client.complete_json(**CALL).cached is False  # nothing was cached, so this calls again
    assert len(fake.calls) == 2


def test_response_rejected_by_the_caller_is_not_cached(client, fake):
    def must_be_true(data):
        if data["ok"] is not True:
            raise ValueError("ok must be true")

    fake.replies.append(fake.reply('{"ok": false}'))
    with pytest.raises(InvalidResponse, match="ok must be true"):
        client.complete_json(**CALL, validate=must_be_true)
    assert client.complete_json(**CALL, validate=must_be_true).data == {"ok": True}
    assert len(fake.calls) == 2


def test_error_body_on_http_200_is_an_invalid_response(client, fake):
    fake.replies.append({"error": {"code": 502, "message": "model is down"}})
    with pytest.raises(InvalidResponse, match="model is down"):
        client.complete_json(**CALL)


def test_spend_report_groups_the_ledger_by_purpose(client, fake, tmp_path):
    client.complete_json(**CALL)
    client.complete_json(**{**CALL, "purpose": "translator"}, repetition=1)
    client.complete_json(**{**CALL, "purpose": "translator"}, repetition=2)
    report = spend_report(tmp_path / "config" / "llm.yaml", check_remote=False)
    assert report["by_purpose"] == {"classifier": Decimal("0.000123"), "translator": Decimal("0.000246")}
    assert report["total_usd"] == Decimal("0.000369")
    assert report["budget_usd"] == Decimal("5.00")
    assert report["calls"] == 3
    assert "remote_delta_usd" not in report


def test_spend_report_compares_the_ledger_with_the_key_usage(client, fake, tmp_path):
    client.complete_json(**CALL)
    # The key had used 5.669770345 before this project; it now reports 5.669900345.
    report = spend_report(
        tmp_path / "config" / "llm.yaml", check_remote=True, key_usage=lambda: Decimal("5.669900345")
    )
    assert report["remote_delta_usd"] == Decimal("0.000130000")
    assert report["difference_usd"] == Decimal("0.000007000")  # usage on the key that is not in the ledger


def test_a_key_given_to_the_client_is_used_and_the_environment_is_not_read(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    client = LLMClient(write_config(tmp_path), api_key="sk-or-v1-GIVEN-DIRECTLY")
    assert client._key() == "sk-or-v1-GIVEN-DIRECTLY"
    with pytest.raises(MissingKey):
        LLMClient(write_config(tmp_path))._key()


def test_the_http_client_never_retries_by_itself(monkeypatch):
    # A retry inside the HTTP client could be charged without a ledger line or a budget check.
    import openai

    from validator.llm import _openrouter_transport

    seen = {}
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: seen.update(kwargs))
    _openrouter_transport("https://openrouter.ai/api/v1", "sk-or-v1-NOT-A-REAL-KEY")
    assert seen["max_retries"] == 0
