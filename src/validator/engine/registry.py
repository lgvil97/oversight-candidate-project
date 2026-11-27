"""Binds rule functions to their catalogue entries by rule ID."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from validator.engine.catalogue import Policy, PolicyError, check_implementations
from validator.engine.decision import Decision
from validator.engine.params import Params
from validator.models import Receipt

if TYPE_CHECKING:
    from validator.engine.facts import Facts

RuleFn = Callable[[Receipt, "Facts", Params], Decision]

_REGISTRY: dict[str, RuleFn] = {}

# Exception and signal rules that have no implementation yet. The implementation check
# tolerates exactly these, and nothing else may be missing.
NOT_YET_IMPLEMENTED = frozenset(
    {
        "MEAL-01", "MEAL-02", "ALC-01", "ALC-02", "ALC-03", "ENT-01",
        "GIFT-01", "GIFT-03", "GIFT-04",
        "PERS-01", "PERS-02", "HEALTH-01", "LAUNDRY-01",
        "TECH-02", "TECH-03", "TECH-04",
        "DOC-01", "DOC-02", "DOC-03", "DOC-04",
        "REG-01", "REG-02", "REG-03", "REG-04",
        "TIME-01", "TIME-02", "TIME-03", "TIME-04",
    }
)  # fmt: skip


def rule(rule_id: str) -> Callable[[RuleFn], RuleFn]:
    """Register a function as the implementation of ``rule_id``."""

    def register(fn: RuleFn) -> RuleFn:
        if rule_id in _REGISTRY:
            raise PolicyError(f"{rule_id}: two implementations registered")
        _REGISTRY[rule_id] = fn
        return fn

    return register


def implementations(policy: Policy) -> dict[str, RuleFn]:
    """Every rule's implementation: the registered functions, plus one generated from each
    row of the category-ban table. Raises ``PolicyError`` unless every exception and signal
    rule has exactly one."""
    # Importing the rules package runs the @rule decorators.
    from validator.engine import rules  # noqa: F401
    from validator.engine.rules.bans import make_category_ban

    found = dict(_REGISTRY)
    for rule_id, category in policy.tables.category_bans:
        if rule_id in found:
            raise PolicyError(f"{rule_id}: implemented both as a function and as a category-ban row")
        found[rule_id] = make_category_ban(rule_id, category)
    check_implementations(policy, set(found), pending=NOT_YET_IMPLEMENTED)
    return found
