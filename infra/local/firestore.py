"""Run one local Firestore project with verified snapshots across container restarts."""

import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
from urllib.request import Request, urlopen


def main():
    project = os.environ.get("FIRESTORE_PROJECT_ID", "demo-capstone")
    state = Path("/state")
    state.mkdir(exist_ok=True)
    marker = state / "snapshot.json"
    args = ["java", "-Duser.language=en", "-cp",
            "/google-cloud-sdk/platform/cloud-firestore-emulator/cloud-firestore-emulator.jar",
            "com.google.cloud.datastore.emulator.firestore.CloudFirestore", "start",
            "--host=0.0.0.0", "--port=8085", "--database-mode=firestore-native",
            f"--project_id={project}", "--single_project_mode=true", "--single_project_mode_error=true"]
    generation = 0
    if marker.exists():
        saved = json.loads(marker.read_text())
        if saved["project"] != project:
            raise RuntimeError("The saved Firestore project differs from FIRESTORE_PROJECT_ID")
        metadata = Path(saved["metadata"])
        if not metadata.is_file():
            raise RuntimeError("The saved Firestore snapshot is incomplete")
        args.append(f"--import-data={metadata}")
        generation = saved["generation"]
    stopping = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.set())
    process = subprocess.Popen(args)

    def snapshot():
        nonlocal generation
        next_generation = generation + 1
        name = f"snapshot-{next_generation % 2}"
        body = json.dumps({"database": f"projects/{project}/databases/(default)",
                           "export_directory": str(state), "export_name": name}).encode()
        request = Request(f"http://127.0.0.1:8085/emulator/v1/projects/{project}:export",
                          data=body, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=40) as response:
            if response.status != 200:
                raise RuntimeError("Firestore snapshot failed")
        metadata = state / name / f"{name}.overall_export_metadata"
        if not metadata.is_file():
            raise RuntimeError("Firestore snapshot has no metadata")
        temporary = marker.with_suffix(".tmp")
        temporary.write_text(json.dumps({"project": project, "generation": next_generation,
                                         "metadata": str(metadata)}))
        temporary.replace(marker)
        generation = next_generation

    next_snapshot = time.monotonic() + 30
    while process.poll() is None:
        if stopping.wait(0.25):
            try:
                snapshot()
            finally:
                process.terminate()
                process.wait(timeout=10)
            return
        if time.monotonic() >= next_snapshot:
            try:
                snapshot()
            except Exception as exc:
                print(f"Firestore snapshot unavailable: {type(exc).__name__}", flush=True)
            next_snapshot = time.monotonic() + 30
    raise SystemExit(process.returncode)


if __name__ == "__main__":
    main()
