"""The policy engine: deterministic code, no model call.

Facts are derived once per receipt, each rule returns one decision, and the disposition is
computed from the decisions. Thresholds, tables and rule metadata come from config/policy.yaml.
"""
