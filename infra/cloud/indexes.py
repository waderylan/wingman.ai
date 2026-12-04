"""Create missing declared Firestore indexes before deploying the coordinator."""

import json
import subprocess
from pathlib import Path


def ensure():
    definitions = json.loads(Path(__file__).with_name("firestore.indexes.json").read_text(encoding="utf-8"))["indexes"]
    result = subprocess.run(["gcloud", "firestore", "indexes", "composite", "list",
                             "--database=(default)", "--format=json", "--quiet"],
                            check=True, capture_output=True, text=True)
    existing = json.loads(result.stdout)
    for definition in definitions:
        def matches(index):
            collection = index["name"].split("/collectionGroups/", 1)[1].split("/", 1)[0]
            fields = [field for field in index["fields"] if field["fieldPath"] != "__name__"]
            return (collection == definition["collectionGroup"]
                    and index["queryScope"] == definition["queryScope"] and fields == definition["fields"])

        if any(matches(index) for index in existing):
            continue
        command = ["gcloud", "firestore", "indexes", "composite", "create", "--database=(default)",
                   "--collection-group=" + definition["collectionGroup"],
                   "--query-scope=" + definition["queryScope"].lower().replace("_", "-"), "--quiet"]
        for field in definition["fields"]:
            setting = ("array-config=" + field["arrayConfig"].lower() if "arrayConfig" in field
                       else "order=" + field["order"].lower())
            command.append("--field-config=field-path=" + field["fieldPath"] + "," + setting)
        subprocess.run(command, check=True)


if __name__ == "__main__":
    ensure()
