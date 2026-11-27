"""Stage 1: clean each line's text and translate the non-English lines.

Translation is its own step, so a wrong answer later can be traced to translation or to
classification. English lines make no model call.
"""

import json
import unicodedata
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from validator.llm import InvalidResponse, LLMClient
from validator.models import NormalisedItem, Receipt

PROMPT_VERSION = "v1"
_PROMPT = Path(__file__).parent / "prompts" / f"translator_{PROMPT_VERSION}.md"

_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"line_id": {"type": "string"}, "text_en": {"type": "string"}},
                "required": ["line_id", "text_en"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["lines"],
    "additionalProperties": False,
}


class _Line(BaseModel):
    model_config = ConfigDict(extra="ignore")
    line_id: str
    text_en: str


class _Answer(BaseModel):
    model_config = ConfigDict(extra="ignore")
    lines: list[_Line]


def clean(text: str) -> str:
    """Unicode NFKC (full-width letters become ordinary ones), trimmed, whitespace collapsed."""
    return " ".join(unicodedata.normalize("NFKC", text).split())


def render_translation_messages(items: Sequence[NormalisedItem]) -> list[dict]:
    """The request for the non-English lines of ``items``: the line ID, language and text only."""
    lines = [
        {"line_id": item.line_id, "language": item.language, "text": item.description_clean}
        for item in items
        if item.language != "en"
    ]
    return [
        {"role": "system", "content": _PROMPT.read_text(encoding="utf-8").strip()},
        {"role": "user", "content": json.dumps({"lines": lines}, ensure_ascii=False, indent=2)},
    ]


def normalise(receipt: Receipt, llm: LLMClient) -> tuple[NormalisedItem, ...]:
    """One NormalisedItem per line, in receipt order."""
    items = [
        NormalisedItem(
            line_id=line.line_id,
            description_raw=line.description_raw,
            description_clean=clean(line.description_raw),
            description_en=clean(line.description_raw),
            language=line.language,
        )
        for line in receipt.line_items
    ]
    foreign = [item for item in items if item.language != "en"]
    if not foreign:
        return tuple(items)

    english = _translate(items, len(foreign), llm)
    return tuple(
        item.model_copy(update={"description_en": english[item.line_id]}) if item.line_id in english else item
        for item in items
    )


def _translate(items: Sequence[NormalisedItem], count: int, llm: LLMClient) -> dict[str, str]:
    """English text by line ID. A line the translator leaves out, or a translation that fails
    twice, keeps its original text: the classifier is shown the raw text as well."""
    wanted = {item.line_id for item in items if item.language != "en"}
    for _attempt in range(2):
        try:
            result = llm.complete_json(
                model=llm.default_model,
                prompt_version=PROMPT_VERSION,
                purpose="translator",
                messages=render_translation_messages(items),
                schema=_SCHEMA,
                max_tokens=200 + 80 * count,
                validate=_Answer.model_validate,
            )
        except InvalidResponse:
            continue
        answer = _Answer.model_validate(result.data)
        return {
            line.line_id: clean(line.text_en)
            for line in answer.lines
            if line.line_id in wanted and line.text_en.strip()
        }
    return {}
