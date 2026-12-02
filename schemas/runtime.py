"""Identity of the source tree loaded by a running service."""

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import subprocess


def source_identity() -> dict:
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for directory in ("coordinator/app", "representative", "plugins/adk-agent", "plugins/text-agent",
                      "schemas", "domains", "shared"):
        sources = []
        for folder, directories, files in os.walk(root / directory):
            directories[:] = sorted(d for d in directories if d not in (".venv", "__pycache__", "tests"))
            sources.extend(Path(folder) / name for name in files if Path(name).suffix in (".py", ".json"))
        for path in sorted(sources):
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
    revision = os.environ.get("SOURCE_REVISION")
    if not revision and (root / ".git").exists():
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
                                  text=True, check=True).stdout.strip()
    return {"revision": revision, "source_sha256": digest.hexdigest(), "pid": os.getpid(),
            "started_at": datetime.now(timezone.utc).isoformat()}
