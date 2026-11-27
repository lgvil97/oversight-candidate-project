"""Loads config/policy.yaml and checks it against the policy documents.

The engine refuses to run on a catalogue that disagrees with the documents. This is how a
policy update is caught: if a document changes underneath the config, loading fails and names
the rule (or the threshold) that no longer matches.
"""

import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, get_args

import yaml
from pydantic import ValidationError

from validator.engine.params import Params, Severity, Tables
from validator.models import Kind, Recipient
from validator.policy_docs import DocRule, parse_policy_docs, plain

_REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = _REPO_ROOT / "config" / "policy.yaml"
DOCS_DIR = _REPO_ROOT / "data" / "policy-docs"

RuleKind = Literal["exception", "signal", "mechanic"]
Scope = Literal["line", "receipt"]

_SEVERITIES = get_args(Severity)
_KINDS = set(get_args(Kind))
_RECIPIENT_TYPES = set(get_args(Recipient.model_fields["type"].annotation))
_MCC_TIERS = {"high", "medium", "low"}
# Trigger keys: those that take a list of values, and those that are true or false.
_LIST_TRIGGERS = ("categories", "kinds", "recipient_types", "mcc_tier", "declared_types", "entities")
_FLAG_TRIGGERS = ("always", "has_recipient", "has_uncertain")
# The one threshold the policy text gives no number for.
_PARAMS_WITHOUT_QUOTE = {"exc03_min_confidence"}


class PolicyError(Exception):
    """The catalogue and the policy documents disagree, or the config is malformed."""


@dataclass(frozen=True)
class RuleSpec:
    rule_id: str
    doc: str
    kind: RuleKind
    severity: str | None  # exceptions only
    scope: Scope | None  # exceptions only
    triggers: dict[str, Any]
    quote: str  # verbatim sentence from the rule, shown as evidence
    text: str  # the rule's full text from its document


@dataclass(frozen=True)
class Policy:
    params: Params
    tables: Tables
    rules: dict[str, RuleSpec]
    version: str  # sha256 over the policy documents and the config


def load_policy(config_path: Path = CONFIG_PATH, docs_dir: Path = DOCS_DIR) -> Policy:
    """Load the catalogue, or raise ``PolicyError`` naming what does not match the documents."""
    try:
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        doc_rules = parse_policy_docs(docs_dir)
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise PolicyError(str(error)) from error
    if not isinstance(config, dict) or set(config) != {"params", "tables", "rules"}:
        raise PolicyError("policy.yaml must have exactly the keys: params, tables, rules")

    try:
        tables = Tables.model_validate(config["tables"])
    except ValidationError as error:
        raise PolicyError(f"tables: {error}") from error
    rules = _load_rules(config["rules"], doc_rules, tables)
    params = _load_params(config["params"], doc_rules)
    _check_tables(tables, rules)
    return Policy(params=params, tables=tables, rules=rules, version=_version(config_path, docs_dir))


def _load_rules(entries: dict, doc_rules: dict[str, DocRule], tables: Tables) -> dict[str, RuleSpec]:
    missing = sorted(set(doc_rules) - set(entries))
    if missing:
        raise PolicyError(f"rules in the policy documents but not in the catalogue: {', '.join(missing)}")
    unknown = sorted(set(entries) - set(doc_rules))
    if unknown:
        raise PolicyError(f"rules in the catalogue but not in any policy document: {', '.join(unknown)}")

    rules = {}
    for rule_id, entry in entries.items():
        doc_rule = doc_rules[rule_id]
        extra = set(entry) - {"doc", "kind", "severity", "scope", "triggers", "quote"}
        if extra:
            raise PolicyError(f"{rule_id}: unknown keys {sorted(extra)}")
        kind, severity, scope = entry.get("kind"), entry.get("severity"), entry.get("scope")
        triggers = entry.get("triggers") or {}
        quote = entry.get("quote", "")

        if entry.get("doc") != doc_rule.doc:
            raise PolicyError(f"{rule_id}: catalogue says {entry.get('doc')}, found in {doc_rule.doc}")
        if kind not in get_args(RuleKind):
            raise PolicyError(f"{rule_id}: kind must be one of {get_args(RuleKind)}, got {kind!r}")
        if not quote or plain(quote) not in doc_rule.text:
            raise PolicyError(f"{rule_id}: quote not found in the rule's text in {doc_rule.doc}: {quote!r}")
        if kind == "exception":
            if severity not in _SEVERITIES:
                raise PolicyError(f"{rule_id}: severity must be one of {_SEVERITIES}, got {severity!r}")
            if f"**{severity}**" not in doc_rule.lead:
                raise PolicyError(
                    f"{rule_id}: severity {severity!r} is not the one in bold in {doc_rule.doc}"
                )
            if scope not in get_args(Scope):
                raise PolicyError(f"{rule_id}: scope must be one of {get_args(Scope)}, got {scope!r}")
        elif severity is not None or scope is not None:
            raise PolicyError(f"{rule_id}: a {kind} has no severity and no scope")
        if kind == "mechanic" and triggers:
            raise PolicyError(f"{rule_id}: a mechanic is never retrieved and has no triggers")
        if kind != "mechanic":
            _check_triggers(rule_id, triggers, tables)

        rules[rule_id] = RuleSpec(
            rule_id=rule_id,
            doc=doc_rule.doc,
            kind=kind,
            severity=severity,
            scope=scope,
            triggers=triggers,
            quote=quote,
            text=doc_rule.text,
        )
    return rules


def _check_triggers(rule_id: str, triggers: dict, tables: Tables) -> None:
    if not triggers:
        raise PolicyError(f"{rule_id}: no triggers; use `always: true` for a rule that always applies")
    if set(triggers) == {"any_of"}:
        alternatives = triggers["any_of"]
        if not isinstance(alternatives, list) or not alternatives:
            raise PolicyError(f"{rule_id}: any_of must be a non-empty list of trigger sets")
        for alternative in alternatives:
            _check_trigger_set(rule_id, alternative, tables)
    else:
        _check_trigger_set(rule_id, triggers, tables)


def _check_trigger_set(rule_id: str, triggers: dict, tables: Tables) -> None:
    allowed = {
        "categories": set(tables.categories),
        "kinds": _KINDS,
        "recipient_types": _RECIPIENT_TYPES,
        "mcc_tier": _MCC_TIERS,
        "declared_types": set(tables.doc03_coverage),
        "entities": set(tables.entities) | {"GLOBAL"},
    }
    if not isinstance(triggers, dict) or not triggers:
        raise PolicyError(f"{rule_id}: a trigger set must be a non-empty mapping")
    for key, value in triggers.items():
        if key in _FLAG_TRIGGERS:
            if not isinstance(value, bool):
                raise PolicyError(f"{rule_id}: trigger {key} must be true or false")
        elif key in _LIST_TRIGGERS:
            if not isinstance(value, list) or not value or not set(value) <= allowed[key]:
                raise PolicyError(f"{rule_id}: trigger {key} has a value outside {sorted(allowed[key])}")
        else:
            raise PolicyError(f"{rule_id}: unknown trigger key {key!r}")


def _load_params(entries: dict, doc_rules: dict[str, DocRule]) -> Params:
    values = {}
    for name, entry in entries.items():
        rule_id, quote = entry.get("rule"), entry.get("quote")
        if rule_id not in doc_rules:
            raise PolicyError(f"params.{name}: source rule {rule_id!r} is not in the policy documents")
        if name in _PARAMS_WITHOUT_QUOTE:
            if quote is not None:
                raise PolicyError(f"params.{name}: the policy gives no number for it, so it has no quote")
        elif not quote or plain(quote) not in doc_rules[rule_id].text:
            raise PolicyError(f"params.{name}: quote not found in the text of {rule_id}: {quote!r}")
        value = entry.get("value")
        if quote and re.search(r"\d", quote) and re.fullmatch(r"\d+(\.\d+)?", str(value)):
            # The sentence states the number: the configured value must be that number.
            if not re.search(rf"(?<![\d.])0*{re.escape(str(value))}(?!\d)", quote):
                raise PolicyError(f"params.{name}: value {value} is not the number in its quote: {quote!r}")
        # A decimal written as a YAML float would pass through binary floating point.
        if isinstance(value, float):
            raise PolicyError(f'params.{name}: write decimal values in quotes, e.g. "0.5"')
        values[name] = Decimal(value) if isinstance(value, str) and _is_number(value) else value
    try:
        return Params.model_validate(values)
    except ValidationError as error:
        raise PolicyError(f"params: {error}") from error


def _is_number(text: str) -> bool:
    try:
        Decimal(text)
    except ArithmeticError:
        return False
    return True


def _check_tables(tables: Tables, rules: dict[str, RuleSpec]) -> None:
    categories = set(tables.categories)
    referenced = {
        "meal_spend_categories": set(tables.meal_spend_categories),
        "doc03_ignored": set(tables.doc03_ignored),
        "doc03_coverage": {c for covered in tables.doc03_coverage.values() for c in covered},
        "category_bans": {category for _, category in tables.category_bans},
    }
    for table, used in referenced.items():
        if not used <= categories:
            raise PolicyError(f"tables.{table}: unknown categories {sorted(used - categories)}")
    for rule_id, _ in tables.category_bans:
        spec = rules.get(rule_id)
        if spec is None or spec.kind != "exception" or spec.scope != "line":
            raise PolicyError(f"tables.category_bans: {rule_id} is not a line-scope exception rule")


def check_implementations(policy: Policy, implemented: set[str]) -> None:
    """Every exception and signal rule has an implementation; a mechanic has none.

    The registry guarantees there is never more than one.
    """
    raising = {rule_id for rule_id, spec in policy.rules.items() if spec.kind != "mechanic"}
    missing = sorted(raising - implemented)
    if missing:
        raise PolicyError(f"rules with no implementation: {', '.join(missing)}")
    unexpected = sorted(implemented - raising)
    if unexpected:
        raise PolicyError(
            f"implementations for rules that raise nothing or do not exist: {', '.join(unexpected)}"
        )


def _version(config_path: Path, docs_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in [*sorted(docs_dir.glob("*.md")), config_path]:
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()
