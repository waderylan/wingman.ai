"""Deployment resolves the CLI and requires the declared index to be ready."""

import json
from types import SimpleNamespace

import pytest

from infra.cloud import indexes


@pytest.mark.parametrize("state", [None, "READY", "CREATING"])
def test_index_deployment_resolves_cli_and_preserves_existing_indexes(monkeypatch, state):
    executable = "C:/Cloud SDK/bin/gcloud.CMD"
    calls = []
    definition = {"name": "projects/test/databases/(default)/collectionGroups/groups/indexes/existing",
                  "queryScope": "COLLECTION", "state": state,
                  "fields": [{"fieldPath": "member_owner_ids", "arrayConfig": "CONTAINS"},
                             {"fieldPath": "sync_updated_at", "order": "ASCENDING"},
                             {"fieldPath": "__name__", "order": "ASCENDING"}]}

    def run(command, **kwargs):
        calls.append(command)
        assert command[0] == executable and "--project=test-project" in command
        return SimpleNamespace(stdout=json.dumps([definition] if state else []))

    monkeypatch.setattr(indexes.shutil, "which", lambda name: executable)
    monkeypatch.setattr(indexes.subprocess, "run", run)
    if state == "CREATING":
        with pytest.raises(RuntimeError, match="wait for READY"):
            indexes.ensure("test-project")
    else:
        indexes.ensure("test-project")
    assert len(calls) == (2 if state is None else 1)
    if state is None:
        assert "--collection-group=groups" in calls[1]
        assert "--field-config=field-path=member_owner_ids,array-config=contains" in calls[1]
        assert "--field-config=field-path=sync_updated_at,order=ascending" in calls[1]
