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
    planning_mode: str = "single_step"


def load_settings() -> Settings:
    planning_mode = os.environ.get("COORDINATOR_PLANNING_MODE", "single_step")
    if planning_mode not in ("single_step", "strategy"):
        raise ValueError("COORDINATOR_PLANNING_MODE must be single_step or strategy")
    return Settings(
        project=os.environ.get("GCP_PROJECT_ID") or "demo-capstone",
        database=os.environ.get("FIRESTORE_DATABASE") or "(default)",
        task_queue=os.environ.get("TASK_QUEUE", "local"),
        tasks_queue_name=os.environ.get("CLOUD_TASKS_QUEUE", ""),
        region=os.environ.get("GCP_REGION", ""),
        public_url=os.environ.get("COORDINATOR_URL", "").rstrip("/"),
        tasks_service_account=os.environ.get("TASKS_SERVICE_ACCOUNT", ""),
        planning_mode=planning_mode,
    )
