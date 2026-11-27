"""The one door to a model.

Every model call, from any component or experiment, goes through ``LLMClient.complete_json``
and passes the same steps in this order:

1. Allowlist: the model must be listed in config/llm.yaml.
2. Cache: a response already on disk is returned without a call. In offline mode a miss is an error.
3. Budget: the ledger total plus the worst-case cost of this call must stay within the budget,
   and the same for this run's cap. A refused call raises; there is no fallback model or key.
4. Call: OpenRouter's chat completions endpoint, with a JSON-schema response format,
   ``max_tokens`` always set, and data collection denied.
5. Ledger: one line per paid call in the spend ledger, whether or not the answer was usable.

Only ``OPENROUTER_API_KEY`` is read, from the environment or the local ``.env`` file. It is
sent as a header and never written to the cache, the ledger or a log.

Cost: OpenRouter reports the amount charged in ``usage.cost`` of each response, and that
figure is what the ledger records. If a response carries no cost, it is computed from the
token counts and the prices in the config.
"""

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = _REPO_ROOT / "config" / "llm.yaml"
ENV_FILE = _REPO_ROOT / ".env"
KEY_NAME = "OPENROUTER_API_KEY"

_MILLION = Decimal(1_000_000)
# Only providers that do not collect the data, and only ones that honour every parameter sent
# (so the JSON-schema response format is never silently dropped).
_PROVIDER = {"data_collection": "deny", "require_parameters": True}

Transport = Callable[[dict], dict]


class BudgetExceeded(Exception):
    """The call was refused: it could take spend past the budget or the run cap."""


class CacheMiss(Exception):
    """Offline mode, and the response is not in the cache."""


class ModelNotAllowed(Exception):
    """The model is not on the allowlist in the config."""


class InvalidResponse(Exception):
    """The model answered with something that is not the JSON asked for. Nothing was cached."""


class MissingKey(Exception):
    """A paid call was needed and OPENROUTER_API_KEY is not set."""


@dataclass(frozen=True)
class LLMResult:
    data: dict
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal  # what the answer cost when it was made
    cached: bool  # True when it came from the cache and nothing was spent now
    cache_key: str


def worst_case_cost(request_bytes: int, max_tokens: int, prices: dict) -> Decimal:
    """An upper bound on what a call can cost, known before it is made.

    A token is at least one byte of text, so the size of the request in bytes bounds the
    input tokens, and ``max_tokens`` bounds the output.
    """
    return (request_bytes * prices["input_per_mtok"] + max_tokens * prices["output_per_mtok"]) / _MILLION


class LLMClient:
    def __init__(
        self,
        config_path: Path = CONFIG_PATH,
        *,
        offline: bool = False,
        transport: Transport | None = None,
        api_key: str | None = None,
    ):
        config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        root = Path(config_path).resolve().parent.parent
        self.offline = offline
        self.base_url: str = config["base_url"]
        self.default_model: str = config["default_model"]
        self.budget_usd = Decimal(config["budget_usd"])
        self.run_cap_usd = Decimal(config["run_cap_usd"])
        self.cache_dir = root / config["cache_dir"]
        self.ledger_path = root / config["ledger_path"]
        self.models = {
            name: {
                "input_per_mtok": Decimal(entry["input_per_mtok"]),
                "output_per_mtok": Decimal(entry["output_per_mtok"]),
                "accepts_temperature": bool(entry["accepts_temperature"]),
            }
            for name, entry in config["models"].items()
        }
        self._transport = transport
        # A key handed in by the caller (a deployed service that read it from a secret store).
        # Otherwise it is read from the environment or .env when a paid call is first needed.
        self._api_key = api_key
        self._run_spent = Decimal(0)

    def _key(self) -> str:
        return self._api_key or _api_key()

    def complete_json(
        self,
        *,
        model: str,
        prompt_version: str,
        purpose: str,
        messages: list[dict],
        schema: dict,
        max_tokens: int,
        repetition: int = 0,
        validate: Callable[[dict], Any] | None = None,
    ) -> LLMResult:
        """Ask ``model`` for a JSON object that follows ``schema``.

        ``repetition`` separates deliberate repeats of the same request in the cache.
        ``validate`` may raise on an answer the caller cannot use; such an answer is not cached.
        """
        # 1. Allowlist
        if model not in self.models:
            raise ModelNotAllowed(f"{model} is not on the allowlist in the model config")
        prices = self.models[model]

        # 2. Cache
        request = {
            "model": model,
            "prompt_version": prompt_version,
            "messages": messages,
            "schema": schema,
            "max_tokens": max_tokens,
            "repetition": repetition,
        }
        key = _cache_key(request)
        cache_file = self.cache_dir / f"{key}.json"
        if cache_file.exists():
            response = json.loads(cache_file.read_text(encoding="utf-8"))["response"]
            return LLMResult(
                data=response["data"],
                model=response["model"],
                tokens_in=response["tokens_in"],
                tokens_out=response["tokens_out"],
                cost_usd=Decimal(response["cost_usd"]),
                cached=True,
                cache_key=key,
            )
        if self.offline:
            raise CacheMiss(
                f"offline mode and no cached response for {purpose} ({prompt_version}, key {key[:12]})"
            )

        # 3. Budget
        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "result", "strict": True, "schema": schema},
            },
            "provider": _PROVIDER,
        }
        if prices["accepts_temperature"]:
            payload["temperature"] = 0
        worst = worst_case_cost(len(_canonical(payload).encode("utf-8")), max_tokens, prices)
        spent = self.spent_usd()
        if spent + worst > self.budget_usd:
            raise BudgetExceeded(
                f"refused: ${spent} already spent and this call could cost ${worst}, "
                f"above the budget of ${self.budget_usd}"
            )
        if self._run_spent + worst > self.run_cap_usd:
            raise BudgetExceeded(
                f"refused: this run has spent ${self._run_spent} and this call could cost ${worst}, "
                f"above the run cap of ${self.run_cap_usd}"
            )

        # 4. Call
        transport = self._transport or _openrouter_transport(self.base_url, self._key())
        raw = transport(payload)

        # 5. Ledger: a call that returned usage was charged, whatever came back.
        usage = raw.get("usage") or {}
        tokens_in, tokens_out = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
        if usage.get("cost") is not None:
            cost = Decimal(str(usage["cost"]))
        else:
            cost = (tokens_in * prices["input_per_mtok"] + tokens_out * prices["output_per_mtok"]) / _MILLION
        if usage:
            self._append_ledger(purpose, model, tokens_in, tokens_out, cost, key)
            self._run_spent += cost

        data = _parse(raw)
        if validate is not None:
            try:
                validate(data)
            except Exception as error:
                raise InvalidResponse(f"the answer does not fit what was asked for: {error}") from error

        self._write_cache(cache_file, key, request, purpose, raw, data, tokens_in, tokens_out, cost)
        return LLMResult(
            data=data,
            model=raw.get("model", model),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost,
            cached=False,
            cache_key=key,
        )

    def spent_usd(self) -> Decimal:
        """Total recorded in the ledger."""
        return sum((Decimal(line["cost_usd"]) for line in read_ledger(self.ledger_path)), Decimal(0))

    def _append_ledger(self, purpose, model, tokens_in, tokens_out, cost: Decimal, key: str) -> None:
        line = {
            "time": datetime.now(UTC).isoformat(timespec="seconds"),
            "purpose": purpose,
            "model": model,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cost_usd": str(cost),
            "cache_key": key,
        }
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")

    def _write_cache(self, cache_file, key, request, purpose, raw, data, tokens_in, tokens_out, cost) -> None:
        record = {
            "key": key,
            "purpose": purpose,
            "request": request,
            "response": {
                "data": data,
                "model": raw.get("model", request["model"]),
                "provider": raw.get("provider"),
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "cost_usd": str(cost),
            },
        }
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(record, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        temporary = cache_file.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(cache_file)


def read_ledger(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def spend_report(
    config_path: Path = CONFIG_PATH, *, check_remote: bool, key_usage: Callable[[], Decimal] | None = None
) -> dict:
    """Ledger total by purpose. With ``check_remote``, also the change in the key's usage that
    OpenRouter reports since the baseline in the config. The ledger is this project's record;
    the key's own figure can include usage that is not ours."""
    client = LLMClient(config_path)
    config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    lines = read_ledger(client.ledger_path)
    by_purpose: dict[str, Decimal] = {}
    for line in lines:
        by_purpose[line["purpose"]] = by_purpose.get(line["purpose"], Decimal(0)) + Decimal(line["cost_usd"])
    total = sum(by_purpose.values(), Decimal(0))
    report = {
        "by_purpose": dict(sorted(by_purpose.items())),
        "total_usd": total,
        "budget_usd": client.budget_usd,
        "calls": len(lines),
        "tokens_in": sum(line.get("tokens_in", 0) for line in lines),
        "tokens_out": sum(line.get("tokens_out", 0) for line in lines),
    }
    if check_remote:
        usage = key_usage() if key_usage else _key_usage(client.base_url, _api_key())
        baseline = Decimal(config["usage_baseline_usd"])
        report["remote_usage_usd"] = usage
        report["remote_delta_usd"] = usage - baseline
        report["difference_usd"] = (usage - baseline) - total
    return report


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _cache_key(request: dict) -> str:
    return hashlib.sha256(_canonical(request).encode("utf-8")).hexdigest()


def _parse(raw: dict) -> dict:
    """The JSON object in the model's answer, or InvalidResponse."""
    if raw.get("error"):
        raise InvalidResponse(
            f"the model service returned an error: {raw['error'].get('message', raw['error'])}"
        )
    try:
        choice = raw["choices"][0]
        if choice.get("error"):
            raise InvalidResponse(f"the model service returned an error: {choice['error']}")
        content = choice["message"]["content"]
        data = json.loads(content)
    except InvalidResponse:
        raise
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise InvalidResponse(f"the answer is not a JSON object: {error}") from error
    if not isinstance(data, dict):
        raise InvalidResponse("the answer is JSON but not an object")
    return data


def _api_key() -> str:
    """The OpenRouter key, from the environment or the local .env file. No other key is read."""
    key = os.environ.get(KEY_NAME)
    if not key and ENV_FILE.exists():
        from dotenv import dotenv_values

        key = dotenv_values(ENV_FILE).get(KEY_NAME)
    if not key:
        raise MissingKey(f"{KEY_NAME} is not set in the environment or in .env; it is needed for a paid call")
    return key


def _openrouter_transport(base_url: str, api_key: str) -> Transport:
    """The real HTTP call, through the OpenAI-compatible client pointed at OpenRouter."""
    from openai import OpenAI

    # No retries inside the HTTP client: a retried attempt could be charged without passing the
    # budget check or reaching the ledger. Callers decide whether to ask again.
    client = OpenAI(base_url=base_url, api_key=api_key, max_retries=0)

    def send(payload: dict) -> dict:
        standard = {
            k: payload[k]
            for k in ("model", "messages", "max_tokens", "response_format", "temperature")
            if k in payload
        }
        response = client.chat.completions.with_raw_response.create(
            **standard, extra_body={"provider": payload["provider"]}
        )
        # Parsed from the raw text so that the reported cost never passes through a float.
        return json.loads(response.text, parse_float=Decimal)

    return send


def _key_usage(base_url: str, api_key: str) -> Decimal:
    """Total usage of the key in USD, as OpenRouter reports it."""
    import urllib.request

    request = urllib.request.Request(f"{base_url}/key", headers={"Authorization": f"Bearer {api_key}"})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - fixed https URL from the config
        body = json.loads(response.read().decode("utf-8"), parse_float=Decimal)
    return Decimal(str(body["data"]["usage"]))
