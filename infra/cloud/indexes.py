"""Create missing declared Firestore indexes before deploying the coordinator.

    python infra/cloud/indexes.py --project=<project id>
"""

import argparse
import json
import shutil
import subprocess
from pathlib import Path


def ensure(project: str):
    executable = shutil.which("gcloud")
    if executable is None:
        raise RuntimeError("gcloud is not installed or is absent from PATH")
    definitions = json.loads(Path(__file__).with_name("firestore.indexes.json").read_text(encoding="utf-8"))["indexes"]
    result = subprocess.run([executable, "firestore", "indexes", "composite", "list",
                             "--database=(default)", "--format=json", "--quiet", "--project=" + project],
                            check=True, capture_output=True, text=True)
    existing = json.loads(result.stdout)
    for definition in definitions:
        def matches(index):
            collection = index["name"].split("/collectionGroups/", 1)[1].split("/", 1)[0]
            fields = [field for field in index["fields"] if field["fieldPath"] != "__name__"]
            return (collection == definition["collectionGroup"]
                    and index["queryScope"] == definition["queryScope"] and fields == definition["fields"])

        found = next((index for index in existing if matches(index)), None)
        if found:
            if found["state"] != "READY":
                raise RuntimeError(f"The {definition['collectionGroup']} index is {found['state']}; wait for READY before deploying")
            continue
        command = [executable, "firestore", "indexes", "composite", "create", "--database=(default)",
                   "--collection-group=" + definition["collectionGroup"],
                   "--query-scope=" + definition["queryScope"].lower().replace("_", "-"), "--quiet", "--project=" + project]
        for field in definition["fields"]:
            setting = ("array-config=" + field["arrayConfig"].lower() if "arrayConfig" in field
                       else "order=" + field["order"].lower())
            command.append("--field-config=field-path=" + field["fieldPath"] + "," + setting)
        subprocess.run(command, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    ensure(parser.parse_args().project)
