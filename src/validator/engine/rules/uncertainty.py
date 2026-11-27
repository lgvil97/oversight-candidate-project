"""EXC-03: an item whose category is uncertain raises a review signal, not an exception."""

from validator.engine.decision import Decision, satisfied, signal
from validator.engine.registry import rule


@rule("EXC-03")
def exc_03(receipt, facts, p) -> Decision:
    """The uncertain items are already left out of ``facts.items``, so no other rule sees them."""
    if not facts.uncertain:
        return satisfied("every item's category is known with sufficient confidence")
    lines = ", ".join(item.line_id for item in facts.uncertain)
    threshold = p.exc03_min_confidence
    return signal(f"category confidence below {threshold} for {lines}; left out of every other rule")
