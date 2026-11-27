"""A stand-in for the HTTP call, and a throwaway model configuration."""

import json
from pathlib import Path

import yaml

HAIKU = "anthropic/claude-haiku-5.5"
WARM = "test/accepts-temperature"

MESSAGES = [{"role": "user", "content": "Classify: Draft IPA 16oz"}]
SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def write_config(root: Path, **overrides) -> Path:
    """Write config/llm.yaml under ``root``; the cache and the ledger live under ``root`` too."""
    config = {
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": HAIKU,
        "budget_usd": "5.00",
        "run_cap_usd": "0.50",
        "usage_baseline_usd": "5.669770345",
        "cache_dir": "cache/llm",
        "ledger_path": "outputs/spend_ledger.jsonl",
        "models": {
            HAIKU: {"input_per_mtok": "0.10", "output_per_mtok": "0.50", "accepts_temperature": False},
            WARM: {"input_per_mtok": "1.00", "output_per_mtok": "5.00", "accepts_temperature": True},
        },
        **overrides,
    }
    path = root / "config" / "llm.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


class FakeTransport:
    """Records each request and answers like OpenRouter's chat completions endpoint."""

    def __init__(self, content='{"ok": true}', cost="0.000123", tokens=(120, 30)):
        self.calls: list[dict] = []
        self.content, self.cost, self.tokens = content, cost, tokens
        self.replies: list[dict] = []  # queued raw replies, used before the default one

    def __call__(self, payload: dict) -> dict:
        self.calls.append(payload)
        if self.replies:
            return self.replies.pop(0)
        return self.reply(self.content)

    def reply(self, content, cost="default") -> dict:
        usage = {"prompt_tokens": self.tokens[0], "completion_tokens": self.tokens[1]}
        cost = self.cost if cost == "default" else cost
        if cost is not None:
            usage["cost"] = json.loads(cost, parse_float=__import__("decimal").Decimal)
        return {
            "model": HAIKU,
            "provider": "Anthropic",
            "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": usage,
        }


def ledger_lines(root: Path) -> list[dict]:
    path = root / "outputs" / "spend_ledger.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class AnsweringTransport(FakeTransport):
    """Answers each request from what is in it: a translation request gets its text back, and a
    classification request gets the category given for each line ID in ``categories``."""

    def __init__(self, categories: dict[str, str], recipients: dict[str, dict] | None = None, **kwargs):
        super().__init__(**kwargs)
        self.categories = categories
        self.recipients = recipients or {}

    def __call__(self, payload: dict) -> dict:
        self.calls.append(payload)
        request = json.loads(payload["messages"][-1]["content"])
        if "merchant_name" in request:  # the classifier's view
            lines = [
                {
                    "line_id": line["line_id"],
                    "category": self.categories[line["line_id"]],
                    "confidence": 0.95,
                    "recipient": self.recipients.get(line["line_id"]),
                    "kind": "none",
                    "rationale": "recorded answer",
                }
                for line in request["lines"]
            ]
        else:  # the translator's lines
            lines = [{"line_id": line["line_id"], "text_en": line["text"]} for line in request["lines"]]
        return self.reply(json.dumps({"lines": lines}, ensure_ascii=False))
