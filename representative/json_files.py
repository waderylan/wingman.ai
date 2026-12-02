"""Writing a state file whole: a reader or a crash never leaves it half-written."""

import json
from pathlib import Path


def write_json(path: Path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)
