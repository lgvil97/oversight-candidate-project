"""DSPy's door to the model is the validator's governed client.

How DSPy 3.5 reaches a model (read from the installed source, ``dspy.clients.base_lm``):
an LM no longer implements ``forward()``. It runs through an *engine*, an object with one
method, ``complete(Request) -> Response``, where both types come from ``dspy.lm15``:

    Request   model, system (str or parts), messages (tuple of Message(role, parts)), config
    Response  model, message (Message.assistant([TextPart(text)])), finish_reason, usage

``GovernedEngine`` implements that method by calling ``LLMClient.complete_json``, so every
DSPy request passes the same allowlist, cache, budget check and ledger as the direct
classifier. ``GovernedLM`` is a ``dspy.BaseLM`` built on that engine with DSPy's own cache and
retries switched off: there is one cache and one budget, and a refused call must surface.
"""

import json

import dspy
from dspy.lm15 import Message, Response, TextPart, Usage

from validator.llm import LLMClient


def _text(parts) -> str:
    return "".join(part.text for part in parts if isinstance(part, TextPart))


class GovernedEngine:
    """``complete(Request) -> Response`` through the governed client."""

    def __init__(self, llm: LLMClient, *, purpose: str, prompt_version: str, schema: dict):
        self.llm = llm
        self.purpose = purpose
        self.prompt_version = prompt_version
        self.schema = schema
        # Set by the caller before each request: which repetition this is, and the output limit.
        self.repetition = 0
        self.max_tokens = 1000
        self.calls = 0

    def complete(self, request) -> Response:
        messages = []
        if request.system is not None:
            system = request.system if isinstance(request.system, str) else _text(request.system)
            messages.append({"role": "system", "content": system})
        messages.extend(
            {"role": message.role, "content": _text(message.parts)} for message in request.messages
        )
        self.calls += 1
        result = self.llm.complete_json(
            model=request.model,
            prompt_version=self.prompt_version,
            purpose=self.purpose,
            messages=messages,
            schema=self.schema,
            max_tokens=self.max_tokens,
            repetition=self.repetition,
            validate=self._has_every_field,
        )
        return Response(
            id=None,
            model=result.model,
            message=Message.assistant([TextPart(json.dumps(result.data, ensure_ascii=False))]),
            finish_reason="stop",
            usage=Usage(
                input_tokens=result.tokens_in,
                output_tokens=result.tokens_out,
                total_tokens=result.tokens_in + result.tokens_out,
            ),
        )

    def _has_every_field(self, data: dict) -> None:
        """An answer without the fields the schema requires is not usable and must not be cached."""
        missing = [name for name in self.schema.get("required", []) if name not in data]
        if missing:
            raise ValueError(f"the answer has no {', '.join(missing)}")


class GovernedLM(dspy.BaseLM):
    """A DSPy language model whose every request goes through ``LLMClient``."""

    def __init__(self, llm: LLMClient, *, model: str, purpose: str, prompt_version: str, schema: dict):
        self.governed = GovernedEngine(llm, purpose=purpose, prompt_version=prompt_version, schema=schema)
        # No temperature: the model has none. No DSPy cache and no DSPy retries.
        super().__init__(model, cache=False, num_retries=0, engine=self.governed)
