"""Stage 2: the item classifier.

The model is asked what each item is. It is shown the taxonomy, the merchant and the line
text, and nothing else: not the declared expense type (the employee's claim is the thing
being audited), not the attendee count, the approval reference or any employee field, no
policy threshold, and no answer field.

Whatever the model answers passes the same code guards (``finalise``) before the engine sees
it. Every classifier implementation shares them.
"""

import json
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol, get_args

from pydantic import BaseModel, ConfigDict, ValidationError

from validator.engine.catalogue import Policy
from validator.llm import InvalidResponse, LLMClient
from validator.models import ClassifiedItem, Kind, NormalisedItem, Receipt, Recipient

PROMPT_VERSION = "v1"
_PROMPTS = Path(__file__).parent / "prompts"
TAXONOMY_PATH = Path(__file__).resolve().parents[2] / "data" / "category-taxonomy.md"

_KINDS = get_args(Kind)
_RECIPIENT_TYPES = get_args(Recipient.model_fields["type"].annotation)


class Classifier(Protocol):
    """Anything that turns a receipt's normalised lines into classified items."""

    name: str
    prompt_version: str

    def classify(
        self, receipt: Receipt, items: Sequence[NormalisedItem], *, repetition: int = 0
    ) -> tuple[ClassifiedItem, ...]: ...


def classifier_view(receipt: Receipt, items: Sequence[NormalisedItem]) -> dict:
    """Everything the classifier is shown about a receipt. Nothing else leaves for the model."""
    lines = {line.line_id: line for line in receipt.line_items}
    return {
        "merchant_name": receipt.merchant_name,
        "mcc": receipt.mcc,
        "mcc_description": receipt.mcc_description,
        "currency": receipt.currency,
        "lines": [
            {
                "line_id": item.line_id,
                "text_raw": item.description_raw,
                "text_en": item.description_en,
                "quantity": str(lines[item.line_id].quantity),
                "unit_price": str(lines[item.line_id].unit_price),
            }
            for item in items
        ],
    }


def taxonomy_text(path: Path = TAXONOMY_PATH) -> str:
    """The taxonomy file from its category table to the end: the 21 categories with their
    examples, and its guidance on misleading names."""
    text = path.read_text(encoding="utf-8")
    return text[text.index("| Category |") :].strip()


def render_messages(view: dict, prompt_version: str = PROMPT_VERSION) -> list[dict]:
    template = (_PROMPTS / f"classifier_{prompt_version}.md").read_text(encoding="utf-8")
    return [
        {"role": "system", "content": template.replace("{taxonomy}", taxonomy_text()).strip()},
        {"role": "user", "content": json.dumps(view, ensure_ascii=False, indent=2)},
    ]


def response_schema(categories: Sequence[str]) -> dict:
    """The JSON schema the model's answer must follow."""
    recipient = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "type": {"type": "string", "enum": list(_RECIPIENT_TYPES)},
            "quote": {"type": "string"},
        },
        "required": ["name", "type", "quote"],
        "additionalProperties": False,
    }
    line = {
        "type": "object",
        "properties": {
            "line_id": {"type": "string"},
            "category": {"type": "string", "enum": list(categories)},
            "confidence": {"type": "number"},
            "recipient": {"anyOf": [recipient, {"type": "null"}]},
            "kind": {"type": "string", "enum": list(_KINDS)},
            "rationale": {"type": "string"},
        },
        "required": ["line_id", "category", "confidence", "recipient", "kind", "rationale"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"lines": {"type": "array", "items": line}},
        "required": ["lines"],
        "additionalProperties": False,
    }


class _AnswerLine(BaseModel):
    """The least an answer line must have to be usable. The guards in ``finalise`` do the rest."""

    model_config = ConfigDict(extra="allow")
    line_id: str
    category: str
    confidence: float | int


class _Answer(BaseModel):
    model_config = ConfigDict(extra="ignore")
    lines: list[_AnswerLine]


def finalise(
    receipt: Receipt, items: Sequence[NormalisedItem], raw_lines: list[dict], policy: Policy
) -> tuple[ClassifiedItem, ...]:
    """The code guards, applied to whatever a classifier returned.

    - A line the classifier left out, or gave a category outside the 21, becomes `other` with
      confidence 0, which sends it to EXC-03 instead of to a guess.
    - A line ID that is not on the receipt is dropped.
    - `restricted` is looked up in the taxonomy table, never taken from the model.
    - A recipient is kept only when its quote is found in the line's raw or English text and
      the quote contains the recipient's name, so a person the line does not mention cannot
      raise an exception. Whether a named person is a client, an employee or an official is
      still the model's reading of the text.
    - Confidence is kept between 0 and 1, and an unknown item kind becomes `none`.
    """
    categories = policy.tables.categories
    answers: dict[str, dict] = {}
    for raw in raw_lines:
        if isinstance(raw, dict) and isinstance(raw.get("line_id"), str):
            answers.setdefault(raw["line_id"], raw)

    classified = []
    for item in items:
        raw = answers.get(item.line_id)
        if raw is None:
            classified.append(_unclassified(item, "the classifier returned no answer for this line"))
            continue
        category = raw.get("category")
        if category not in categories:
            classified.append(
                _unclassified(item, f"the classifier returned an unknown category: {category!r}")
            )
            continue
        kind = raw.get("kind")
        classified.append(
            ClassifiedItem(
                line_id=item.line_id,
                category=category,
                restricted=categories[category],
                confidence=_confidence(raw.get("confidence")),
                description_en=item.description_en,
                recipient=_recipient(raw.get("recipient"), item),
                kind=kind if kind in _KINDS else "none",
                rationale=str(raw.get("rationale") or ""),
            )
        )
    return tuple(classified)


def non_itemized(receipt: Receipt, items: Sequence[NormalisedItem]) -> tuple[ClassifiedItem, ...]:
    """A non-itemized charge is `other` by definition (EXC-03), and its contents are unknown.
    It is not sent to a model."""
    return tuple(
        ClassifiedItem(
            line_id=item.line_id,
            category="other",
            restricted=False,
            confidence=Decimal("1"),
            description_en=item.description_en,
            rationale="non-itemized charge: contents unknown",
        )
        for item in items
    )


def _unclassified(item: NormalisedItem, why: str) -> ClassifiedItem:
    return ClassifiedItem(
        line_id=item.line_id,
        category="other",
        restricted=False,
        confidence=Decimal("0"),
        description_en=item.description_en,
        rationale=why,
    )


def _confidence(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        return Decimal("0")
    try:
        confidence = Decimal(str(value))
    except InvalidOperation:
        return Decimal("0")
    if not confidence.is_finite():
        return Decimal("0")
    return min(max(confidence, Decimal("0")), Decimal("1"))


def _recipient(value: Any, item: NormalisedItem) -> Recipient | None:
    if not isinstance(value, dict):
        return None
    name, quote = str(value.get("name") or "").strip(), str(value.get("quote") or "").strip()
    if not name or not quote or value.get("type") not in _RECIPIENT_TYPES:
        return None
    if not any(quote in text for text in (item.description_raw, item.description_clean, item.description_en)):
        return None
    # The quote is the model's evidence for the name: a real word from the line cannot carry a
    # person the line does not mention.
    if name.casefold() not in quote.casefold():
        return None
    return Recipient(name=name, type=value["type"], quote=quote)


class DirectClassifier:
    """A hand-written prompt sent straight to the model, answered as schema-checked JSON."""

    name = "direct"
    prompt_version = PROMPT_VERSION

    def __init__(self, llm: LLMClient, policy: Policy, model: str | None = None, purpose: str = "classifier"):
        self.llm = llm
        self.policy = policy
        self.model = model or llm.default_model
        self.purpose = purpose  # the ledger line this classifier's spend is recorded under
        self._schema = response_schema(list(policy.tables.categories))

    def classify(
        self, receipt: Receipt, items: Sequence[NormalisedItem], *, repetition: int = 0
    ) -> tuple[ClassifiedItem, ...]:
        if not items:
            return ()
        if not receipt.itemized:
            return non_itemized(receipt, items)
        return finalise(receipt, items, self._ask(receipt, items, repetition), self.policy)

    def _ask(self, receipt: Receipt, items: Sequence[NormalisedItem], repetition: int) -> list[dict]:
        """The model's answer lines. An answer that fails validation is asked for once more;
        if it fails again there are no lines, and ``finalise`` marks every item uncertain."""
        for _attempt in range(2):
            try:
                result = self.llm.complete_json(
                    model=self.model,
                    prompt_version=self.prompt_version,
                    purpose=self.purpose,
                    messages=render_messages(classifier_view(receipt, items), self.prompt_version),
                    schema=self._schema,
                    max_tokens=300 + 200 * len(items),
                    repetition=repetition,
                    validate=_Answer.model_validate,
                )
            except InvalidResponse:
                continue
            try:
                _Answer.model_validate(result.data)
            except ValidationError:
                continue
            return result.data["lines"]
        return []
