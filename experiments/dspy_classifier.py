"""Variant B: the classifier written as a DSPy signature, zero-shot.

Same model, same inputs (exactly ``classifier_view``), same taxonomy text, same per-line
answer and the same code guards (``finalise``) as the direct classifier. Only how the prompt
is produced changes: DSPy builds it from a typed signature instead of a hand-written file.
"""

from collections.abc import Sequence
from typing import Literal

import dspy
from pydantic import BaseModel, Field

from experiments.dspy_lm import GovernedLM
from validator.classifier import classifier_view, finalise, non_itemized, response_schema, taxonomy_text
from validator.engine.catalogue import Policy
from validator.llm import BudgetExceeded, CacheMiss, InvalidResponse, LLMClient, MissingKey, ModelNotAllowed
from validator.models import ClassifiedItem, Kind, NormalisedItem, Receipt

PROMPT_VERSION = "dspy-v1"
GOVERNED_REFUSALS = (BudgetExceeded, CacheMiss, MissingKey, ModelNotAllowed)

INSTRUCTIONS = (
    "Classify line items on expense receipts for an audit team.\n\n"
    "Use only the 21 categories in the table below, spelled exactly as in its first column. "
    "Classify what each item is, not the words in its name. The merchant and its category code are "
    "context: they say where the money was spent, not what was bought. Return one entry for every "
    "line you were given, and none for any other line.\n\n"
    "{taxonomy}"
)


class Line(BaseModel):
    line_id: str
    text_raw: str = Field(description="the line text as printed")
    text_en: str = Field(description="the line text in English")
    quantity: str
    unit_price: str


class RecipientAnswer(BaseModel):
    name: str = Field(description="the person's name as written")
    type: Literal["client", "employee", "government_official", "unclear"] = Field(
        description="government_official: a government body, public office or state-owned enterprise; "
        "employee: a colleague or member of staff; client: a client, customer or prospect; "
        "unclear: a person is named and the text does not say which"
    )
    quote: str = Field(description="the words of the line that name the person, copied exactly")


def _line_answer(categories: Sequence[str]) -> type[BaseModel]:
    """The per-line answer type, with the category limited to the taxonomy's 21."""

    class LineAnswer(BaseModel):
        line_id: str
        category: Literal[tuple(categories)]  # type: ignore[valid-type]
        confidence: float = Field(description="0 to 1: how sure you are of the category")
        recipient: RecipientAnswer | None = Field(
            description="only when the line text itself names who the item is for or who the guest is; "
            "otherwise null"
        )
        kind: Kind = Field(
            description="none for almost every line. mobile_handset, prescription_medication and "
            "entertainment_venue (golf, sporting events, theatre, concerts) have category other; "
            "essential_toiletry (toothbrush, toothpaste, deodorant, soap, shampoo) has category personal_care"
        )
        rationale: str = Field(description="one short sentence saying why you chose the category")

    return LineAnswer


def _signature(categories: Sequence[str]) -> type[dspy.Signature]:
    line_answer = _line_answer(categories)

    class ClassifyReceipt(dspy.Signature):
        merchant_name: str | None = dspy.InputField()
        mcc: str = dspy.InputField(desc="merchant category code")
        mcc_description: str | None = dspy.InputField()
        currency: str | None = dspy.InputField()
        lines: list[Line] = dspy.InputField()
        classified_lines: list[line_answer] = dspy.OutputField()  # type: ignore[valid-type]

    return ClassifyReceipt.with_instructions(INSTRUCTIONS.format(taxonomy=taxonomy_text()))


class DspyClassifier:
    """``dspy.Predict`` over a typed signature. Implements the Classifier interface."""

    name = "dspy_zero_shot"
    prompt_version = PROMPT_VERSION
    variant = "B"

    def __init__(self, llm: LLMClient, policy: Policy, model: str | None = None):
        self.policy = policy
        self.model = model or llm.default_model
        categories = list(policy.tables.categories)
        # The same per-line schema as the direct classifier, under DSPy's output field name.
        lines_schema = response_schema(categories)["properties"]["lines"]
        schema = {
            "type": "object",
            "properties": {"classified_lines": lines_schema},
            "required": ["classified_lines"],
            "additionalProperties": False,
        }
        self.lm = GovernedLM(
            llm,
            model=self.model,
            purpose=f"experiment:{self.variant}",
            prompt_version=self.prompt_version,
            schema=schema,
        )
        self.predict = dspy.Predict(_signature(categories))

    def classify(
        self, receipt: Receipt, items: Sequence[NormalisedItem], *, repetition: int = 0
    ) -> tuple[ClassifiedItem, ...]:
        if not items:
            return ()
        if not receipt.itemized:
            return non_itemized(receipt, items)
        return finalise(receipt, items, self._ask(receipt, items, repetition), self.policy)

    def _ask(self, receipt: Receipt, items: Sequence[NormalisedItem], repetition: int) -> list[dict]:
        """The answer lines. An answer DSPy cannot parse is asked for once more (it was not
        cached); if it fails again there are no lines and ``finalise`` marks every item uncertain."""
        view = classifier_view(receipt, items)
        inputs = {**view, "lines": [Line(**line) for line in view["lines"]]}
        engine = self.lm.governed
        engine.repetition = repetition
        engine.max_tokens = 300 + 200 * len(items)  # the same limit as the direct classifier
        for _attempt in range(2):
            try:
                with dspy.context(lm=self.lm, adapter=dspy.JSONAdapter()):
                    prediction = self.predict(**inputs)
                return [line.model_dump() for line in prediction.classified_lines]
            except dspy.utils.exceptions.AdapterParseError:
                continue
            except dspy.utils.exceptions.LMError as error:
                # DSPy wraps whatever the engine raised. An unusable answer is retried; a refusal
                # by the governed client (budget, allowlist, offline cache miss) must surface as itself.
                cause = error.__cause__
                if isinstance(cause, InvalidResponse):
                    continue
                if isinstance(cause, GOVERNED_REFUSALS):
                    raise cause from None
                raise
        return []
