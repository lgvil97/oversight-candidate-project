"""One pure function per rule: ``(receipt, facts, params) -> Decision``.

Importing this package registers every rule function with the registry.
"""

from validator.engine.rules import merchant, uncertainty  # noqa: F401
