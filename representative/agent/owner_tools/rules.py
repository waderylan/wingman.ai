"""Owner-authorized rules tools and their model-facing definitions."""

from representative.agent.loop import Tool, ToolInputError
from representative.agent.rule_compiler import compile_rule, firm_wording
from representative.tools import preferences
from representative.agent.owner_tools.context import OwnerToolTurn


def rules_tools(turn: OwnerToolTurn) -> list[Tool]:
    writes = turn.writes
    said, rule_scope = turn.said, turn.rule_scope
    record = turn.record

    def get_rules(_: dict) -> dict:
        return preferences.load(writes.preferences_path)

    def remove_rule(args: dict) -> dict:
        return record(writes.remove_rule(args["rule_id"], args["revision"]))

    def set_rule(args: dict) -> dict:
        if not isinstance(args.get("revision"), int):
            raise ToolInputError("revision from get_rules is required")
        if args.get("subject") != "owner":
            raise ToolInputError("Only the owner's own rules are stored. Nothing was saved; tell the owner that in one sentence.")
        rule = {k: args[k] for k in ("id", "kind", "text", "scope", "domain", "field", "op", "value", "unit") if k in args}
        if "field" in rule:
            rule["domain"] = "plan"
        pending = turn.task.get("pending_rule")
        if (pending and rule_scope and rule_scope != said and (not rule.get("field") or rule.get("field") == pending.get("field"))):
            rule["id"] = pending["id"]
        owner_text = rule_scope or said
        return record(writes.set_rule(compile_rule(rule, owner_text, turn.domains), args["revision"],
                                      firm_wording(owner_text)))

    field_names = sorted({f["name"] for d in turn.domains.values() for f in d["proposal_fields"]})
    return [
        Tool("get_rules", "The owner's stored rules and the store revision.",
             {"type": "object", "properties": {}}, get_rules),
        Tool("remove_rule", "Remove the identified stored rule at its read revision; must-have removal requires confirmation.",
             {"type": "object", "required": ["rule_id", "revision"], "properties": {
                 "rule_id": {"type": "string"}, "revision": {"type": "integer"}}}, remove_rule),
        Tool("set_rule",
             "Add a rule, or replace the one with the same id. Preserve the owner's applicability condition in scope; empty means all plans. A checkable rule gives field, "
             "op, and value only when its field type and units are supported. For datetime or other unsupported conditions, store the exact owner text without field/op/value/unit.",
             {"type": "object", "required": ["id", "subject", "kind", "text", "revision"],
              "properties": {"id": {"type": "string", "description": "lowercase-with-dashes"},
                             "subject": {"type": "string", "enum": ["owner", "someone_else"],
                                         "description": "owner when the owner states this rule for their own plans; "
                                                        "someone_else for another person's habit, wish or rule"},
                             "kind": {"type": "string", "enum": ["hard", "soft"],
                                      "description": "hard for a must-have, soft for a preference, as the owner says it"},
                             "text": {"type": "string", "description": "the complete rule in the owner's words, including conditions"},
                             "scope": {"type": "string", "maxLength": 1000, "description": "When the owner says the rule applies; empty means all plans"},
                             "domain": {"type": "string", "enum": sorted(turn.domains)},
                             "field": {"type": "string", "enum": field_names},
                             "op": {"type": "string", "enum": ["<=", "<", ">=", ">", "==", "!=", "in", "not_in"]},
                             "value": {"type": ["number", "string", "array"],
                                       "description": "a number for numeric fields, one allowed value, "
                                                      "or a list of values for in / not_in"},
                             "unit": {"type": "string"},
                             "revision": {"type": "integer"}}}, set_rule)
    ]
