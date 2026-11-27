"""Data types that flow through the pipeline.

None of them has a field for the correct answers (``labels``, ``notes``): the loader drops
those before a ``Receipt`` is built, and ``extra="forbid"`` rejects them if they slip through.
"""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class LineItem(_Frozen):
    """One line of a receipt, as printed."""

    line_id: str
    description_raw: str
    language: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal
    amount_usd: Decimal


class Receipt(_Frozen):
    """A receipt as submitted. Fields the source may leave empty are optional."""

    receipt_id: str
    employee_id: str
    employee_country: str
    entity: str
    submitted_expense_type: str
    merchant_name: str | None
    mcc: str
    mcc_description: str | None
    transaction_datetime: datetime | None
    currency: str | None
    fx_rate_to_usd: Decimal | None
    total_amount: Decimal | None
    total_amount_usd: Decimal | None
    attendee_count: int | None
    trip_id: str | None
    trip_nights: int | None
    pre_approval_ref: str | None
    itemized: bool
    line_items: tuple[LineItem, ...]

    @field_validator("mcc", mode="before")
    @classmethod
    def _mcc_as_text(cls, value: object) -> object:
        # A merchant category code is an identifier, not a number: "0742" must keep its zero.
        return str(value) if isinstance(value, int) and not isinstance(value, bool) else value


class Recipient(_Frozen):
    """Who a line item is for, as stated in the line text. ``quote`` is the text that says so."""

    name: str
    type: Literal["client", "employee", "government_official", "unclear"]
    quote: str


# Items the taxonomy has no category for; the engine acts on a kind only when the category is "other".
Kind = Literal[
    "none", "mobile_handset", "prescription_medication", "entertainment_venue", "essential_toiletry"
]


class NormalisedItem(_Frozen):
    """A line after cleaning and translation."""

    line_id: str
    description_raw: str
    description_clean: str
    description_en: str
    language: str


class ClassifiedItem(_Frozen):
    """A line after classification. ``restricted`` comes from the taxonomy table, not the model."""

    line_id: str
    category: str
    restricted: bool
    confidence: Decimal
    description_en: str
    recipient: Recipient | None = None
    kind: Kind = "none"
    rationale: str = ""
