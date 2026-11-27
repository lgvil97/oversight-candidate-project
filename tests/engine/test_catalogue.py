"""The catalogue in config/policy.yaml must agree with the policy documents, or loading fails."""

import shutil
from collections import Counter
from pathlib import Path

import pytest
import yaml

from validator.engine.catalogue import CONFIG_PATH, DOCS_DIR, PolicyError, load_policy

RECEIPT_SCOPE = {
    "MCC-01", "MEAL-01", "MEAL-02", "DOC-01", "DOC-02", "DOC-03", "DOC-04",
    "REG-02", "REG-03", "REG-04", "TIME-03",
}  # fmt: skip


def test_policy_loads(policy):
    assert len(policy.rules) == 41
    assert len(policy.tables.categories) == 21


def test_kinds(policy):
    kinds = Counter(r.kind for r in policy.rules.values())
    assert kinds == {"exception": 31, "signal": 5, "mechanic": 5}


def test_receipt_scope_rules(policy):
    receipt_scope = {r for r, s in policy.rules.items() if s.kind == "exception" and s.scope == "receipt"}
    assert receipt_scope == RECEIPT_SCOPE


def test_restricted_count(policy):
    assert sum(policy.tables.categories.values()) == 10


def test_rule_carries_its_policy_text(policy):
    assert "never" in policy.rules["ALC-03"].text
    assert policy.rules["ALC-03"].doc == "meals-and-entertainment-policy.md"


def test_thresholds_are_exact_decimals(policy):
    from decimal import Decimal

    assert policy.params.meal_cap_domestic_usd == Decimal("75")
    assert policy.params.exc03_min_confidence == Decimal("0.5")
    assert isinstance(policy.params.exc03_min_confidence, Decimal)


def test_catalogue_agrees_with_the_answers_on_document_and_severity(policy, gold):
    # The answers name a document and a severity for every exception they expect.
    for answer in gold.values():
        for expected in answer.exceptions:
            spec = policy.rules[expected.rule_id]
            assert spec.kind == "exception"
            assert spec.doc == expected.policy_doc
            assert expected.severity in {spec.severity, policy.params.health01_prescription_severity}
            assert (spec.scope == "receipt") == (expected.line_ids == ())


def drop_rule(rule_id):
    return lambda cfg: cfg["rules"].pop(rule_id)


def add_rule(rule_id, like):
    return lambda cfg: cfg["rules"].__setitem__(rule_id, dict(cfg["rules"][like]))


def set_quote(rule_id, quote):
    return lambda cfg: cfg["rules"][rule_id].__setitem__("quote", quote)


def set_severity(rule_id, severity):
    return lambda cfg: cfg["rules"][rule_id].__setitem__("severity", severity)


def set_triggers(rule_id, triggers):
    return lambda cfg: cfg["rules"][rule_id].__setitem__("triggers", triggers)


def set_param_value(name, value):
    return lambda cfg: cfg["params"][name].__setitem__("value", value)


def set_param_quote(name, quote):
    return lambda cfg: cfg["params"][name].__setitem__("quote", quote)


def _mutated_config(tmp_path: Path, mutation) -> Path:
    config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    mutation(config)
    path = tmp_path / "policy.yaml"
    path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "mutation, message",
    [
        (drop_rule("ALC-02"), "ALC-02"),  # in the documents, missing from the catalogue
        (add_rule("FAKE-01", like="ALC-02"), "FAKE-01"),  # in the catalogue, not in any document
        (set_quote("TECH-02", "up to $250 per item"), "TECH-02"),  # quote not in the document
        (set_severity("LAUNDRY-01", "high"), "LAUNDRY-01"),  # severity not bold in its paragraph
        (set_param_quote("gift01_cap_usd", "$60 per recipient"), "gift01_cap_usd"),
        (
            set_param_value("tech02_item_cap_usd", "2000"),
            "tech02_item_cap_usd",
        ),  # value not the number quoted
        (set_param_value("tech02_item_cap_usd", "20"), "tech02_item_cap_usd"),
        (set_triggers("ALC-01", {"category": ["alcohol"]}), "ALC-01"),  # unknown trigger key
        (set_triggers("ALC-01", {"categories": ["booze"]}), "ALC-01"),  # category outside the 21
    ],
)
def test_load_fails_loudly(tmp_path, mutation, message):
    with pytest.raises(PolicyError, match=message):
        load_policy(config_path=_mutated_config(tmp_path, mutation))


def test_unmutated_copy_loads(tmp_path):
    # Guards the mutation tests: a copy written back unchanged must still load.
    load_policy(config_path=_mutated_config(tmp_path, lambda cfg: None))


def test_doc_change_is_caught(tmp_path):
    docs = tmp_path / "policy-docs"
    shutil.copytree(DOCS_DIR, docs)
    meals = docs / "meals-and-entertainment-policy.md"
    text = meals.read_text(encoding="utf-8")
    assert "$75 per person per day" in text
    meals.write_text(text.replace("$75 per person per day", "$80 per person per day"), encoding="utf-8")
    with pytest.raises(PolicyError, match="MEAL-01"):
        load_policy(docs_dir=docs)


def test_version_changes_with_config(tmp_path, policy):
    def raise_threshold(cfg):
        cfg["params"]["exc03_min_confidence"]["value"] = "0.6"

    changed = load_policy(config_path=_mutated_config(tmp_path, raise_threshold))
    assert changed.version != policy.version
    assert load_policy().version == policy.version
