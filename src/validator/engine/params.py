"""Thresholds and lookup tables, loaded from config/policy.yaml. No value is set in code."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

Severity = Literal["critical", "high", "medium", "low"]
ApprovalKind = Literal["pre_approval", "vp_approval", "manager_approval", "baggage_delay"]


class Params(BaseModel):
    """Every number a rule compares against. Money is ``Decimal``; counts are ``int``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    meal_cap_domestic_usd: Decimal
    meal_cap_international_usd: Decimal
    meal02_total_usd: Decimal
    alc01_min_attendees: int
    alc02_per_attendee_usd: Decimal
    tech02_item_cap_usd: Decimal
    gift01_cap_usd: Decimal
    gift01_named_min_usd: Decimal
    baggage_allowance_usd: Decimal
    health01_trip_cap_usd: Decimal
    health01_prescription_severity: Severity
    laundry01_min_nights: int
    doc01_itemization_usd: Decimal
    reg02_cap_usd: Decimal
    reg03_cap_eur: Decimal
    reg04_vat_eur: Decimal
    time01_end_hour: int
    exc03_min_confidence: Decimal


class Tables(BaseModel):
    """Lookup tables copied from the policy documents and the category taxonomy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    categories: dict[str, bool]  # the 21 categories -> restricted
    mcc_risk: dict[str, Literal["high", "medium", "low"]]  # an unlisted MCC is low
    on_premise_mccs: frozenset[str]
    alc01_permitted_types: tuple[str, ...]
    meal_types: tuple[str, ...]
    meal_spend_categories: tuple[str, ...]
    gift_declared_types: tuple[str, ...]
    time02_types: tuple[str, ...]
    doc03_coverage: dict[str, frozenset[str]]  # declared expense type -> categories it covers
    doc03_ignored: frozenset[str]
    entities: dict[str, frozenset[str]]  # entity -> country codes; any other country is GLOBAL
    home_currency: dict[str, str]  # country code -> currency
    approval_prefixes: dict[str, ApprovalKind]
    category_bans: tuple[tuple[str, str], ...]  # (rule_id, category)
