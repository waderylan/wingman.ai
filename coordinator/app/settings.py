"""Coordinator configuration from environment variables."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    project: str
    database: str
    task_queue: str  # "local" runs dispatches in-process; "cloud" uses Cloud Tasks
    tasks_queue_name: str
    region: str
    public_url: str
    tasks_service_account: str
    enrollment_token: str  # empty disables enrollment
    allow_local_agent_urls: bool  # local development only: http and loopback or private agent endpoints
    inspect: bool  # the under-the-hood inspector's model-call reads; off unless COORDINATOR_INSPECT=1


def load_settings() -> Settings:
    return Settings(
        project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone",
        database=os.environ.get("FIRESTORE_DATABASE") or "(default)",
        task_queue=os.environ.get("TASK_QUEUE", "local"),
        tasks_queue_name=os.environ.get("CLOUD_TASKS_QUEUE", ""),
        region=os.environ.get("GCP_REGION", ""),
        public_url=os.environ.get("COORDINATOR_URL", "").rstrip("/"),
        tasks_service_account=os.environ.get("TASKS_SERVICE_ACCOUNT", ""),
        enrollment_token=os.environ.get("ENROLLMENT_TOKEN", ""),
        allow_local_agent_urls=os.environ.get("ALLOW_LOCAL_AGENT_URLS") == "1",
        inspect=os.environ.get("COORDINATOR_INSPECT") == "1",
    )
