"""Reading a JSON object out of free text, for agents and models that answer in prose."""

import json


def last_json_object(text: str) -> dict | None:
    """The last top-level JSON object in free text, or None."""
    decoder, found, i = json.JSONDecoder(), None, text.find("{")
    while i != -1:
        try:
            value, end = decoder.raw_decode(text, i)
        except ValueError:
            i = text.find("{", i + 1)
            continue
        found = value if isinstance(value, dict) else found
        i = text.find("{", end)
    return found
