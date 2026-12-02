"""The reply-format line sent with every EvaluateProposal, and the verdicts it allows."""

import json
from functools import cache
from pathlib import Path


@cache
def _properties() -> dict:
    path = Path(__file__).resolve().parent / "messages" / "evaluation.schema.json"
    return json.loads(path.read_text(encoding="utf-8"))["properties"]


def verdicts() -> list[str]:
    return _properties()["verdict"]["enum"]


def reply_format() -> str:
    """The one line, sent with EvaluateProposal, that tells an agent answering in text what to reply."""
    properties = _properties()
    options = lambda values: " | ".join(f'"{v}"' for v in values)
    categories = properties["reasons"]["items"]["properties"]["category"]["enum"]
    return ('Reply with one JSON object: {"verdict": ' + options(verdicts()) +
            ', "reasons": [{"category": ' + options(categories) +
            ', "field": "<one of the proposal\'s fields>"}]}')
