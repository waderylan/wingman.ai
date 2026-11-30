"""Cleanup of structured model output that every caller applies before using it."""

PLACEHOLDERS = ("none", "null")


def without_placeholders(value, schema: dict, definitions: dict | None = None):
    """Reads the text "None" or "null" in a nullable or optional field as empty.

    A nullable field becomes null and an optional one is omitted. Required text and declared enum
    values stay as written.
    """
    definitions = definitions if definitions is not None else schema.get("$defs", {})
    schema = _resolved(schema, definitions)
    if isinstance(value, list):
        return [without_placeholders(item, schema.get("items", {}), definitions) for item in value]
    if not isinstance(value, dict):
        return value
    shape = next((s for s in _variants(schema, definitions) if "properties" in s), {})
    properties, result = shape.get("properties", {}), {}
    for name, item in value.items():
        field = properties.get(name)
        if field is None:
            result[name] = item
        elif not (isinstance(item, str) and item.strip().casefold() in PLACEHOLDERS) or any(
                item in s.get("enum", ()) for s in _variants(field, definitions)):
            result[name] = without_placeholders(item, field, definitions)
        elif any("null" in _types(s) for s in _variants(field, definitions)):
            result[name] = None
        elif name in shape.get("required", ()):
            result[name] = item
    return result


def _resolved(schema: dict, definitions: dict) -> dict:
    return definitions[schema["$ref"].rsplit("/", 1)[-1]] if "$ref" in schema else schema


def _variants(schema: dict, definitions: dict) -> list[dict]:
    schema = _resolved(schema, definitions)
    return [_resolved(s, definitions) for s in schema.get("anyOf", [schema])]


def _types(schema: dict) -> list[str]:
    kind = schema.get("type", [])
    return [kind] if isinstance(kind, str) else kind
