"""Identity of the source tree loaded by a running service."""

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import subprocess


def source_identity() -> dict:
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    search = root / "web_search.py"
    if search.is_file():
        digest.update(b"web_search.py")
        digest.update(search.read_bytes())
    for directory in ("coordinator/app", "representative", "representative/agent", "representative/chat", "representative/models",
                      "representative/a2a_adapter", "representative/disclosure", "representative/tools", "plugins/adk-agent", "schemas", "schemas/messages", "domains"):
        for path in sorted((root / directory).glob("*")):
            if path.is_file() and path.suffix in (".py", ".json"):
                digest.update(path.relative_to(root).as_posix().encode())
                digest.update(path.read_bytes())
    revision = os.environ.get("SOURCE_REVISION")
    if not revision and (root / ".git").exists():
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                                  text=True, check=True).stdout.strip()
    return {"revision": revision, "source_sha256": digest.hexdigest(), "pid": os.getpid(),
            "started_at": datetime.now(timezone.utc).isoformat()}
