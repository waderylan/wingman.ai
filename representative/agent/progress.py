"""The current step of each owner turn in flight, which the owner's browser polls. Labels come from code, never
from model text. Kept in memory only: a turn's step is dropped when the turn ends."""

import time


class Progress:
    def __init__(self):
        self._steps: dict[str, dict] = {}

    def step(self, operation_id: str | None, label: str):
        if operation_id:
            self._steps[operation_id] = {"label": label, "at": time.time()}

    def done(self, operation_id: str | None):
        self._steps.pop(operation_id, None)

    def get(self, operation_id: str) -> dict:
        return self._steps.get(operation_id, {"label": None, "at": None})
