"""Owner path: the one place that writes the owner's records, for chat turns and direct edits alike.

Calendar events and notes are written to Nextcloud and verified by reading them back; rules are written to
the preferences store. Every event is busy unless the caller marks it tentative. Creating, changing, or
removing a must-have (hard rule), or a rule the owner worded firmly, is never saved here directly: it becomes a confirmation thread that pauses
with interrupt() until the owner presses Confirm (agent/confirmation.py). After a saved calendar, note,
or rule change, `after()` tells the groups whose evaluation inputs changed.
"""

import uuid
from threading import Lock
from datetime import datetime
from pathlib import Path

from langgraph.types import Command

from representative.agent.confirmation import CHOICES, build_confirmation_graph, needs_confirmation
from representative.agent.conversation_state import ConversationState
from representative.tools import preferences
from representative.tools.nextcloud import CalendarWriter, Notes, Stale, WriteError, WriteRejected, single_event


def change(saved: bool, kind: str, action: str, title: str, **extra) -> dict:
    """What the owner sees for one write: a result row in chat, the outcome of a direct edit."""
    return {"saved": saved, "kind": kind, "action": action, "title": title,
            "evaluation_input": saved and kind in ("event", "rule", "note"), **extra}


def rule_record(preference: dict) -> dict:
    return {"id": preference["id"], "title": preference["text"],
            **({"domain": preference["domain"]} if "domain" in preference else {}),
            **({"scope": preference["scope"]} if preference.get("scope") else {})}


class OwnerWrites:
    def __init__(self, calendar: CalendarWriter, notes: Notes, preferences_path: Path, domains: dict[str, dict],
                 notifier, checkpointer):
        self.calendar = calendar
        self.notes = notes
        self.preferences_path = preferences_path
        self.domains = domains
        self.notifier = notifier
        self.checkpointer = checkpointer
        self.confirmations = build_confirmation_graph(self._apply_confirmed, checkpointer)
        self.operations = ConversationState(preferences_path.with_name("owner_operations.sqlite"))
        self._note_lock = Lock()

    def _write(self, kind: str, action: str, title: str, run) -> dict:
        try:
            record = run()
        except Stale as exc:
            return change(False, kind, action, title, error=str(exc), stale=True)
        except WriteRejected as exc:
            return change(False, kind, action, title, error=str(exc), retryable=True)
        except (WriteError, preferences.PreferenceError) as exc:
            return change(False, kind, action, title, error=str(exc))
        return change(True, kind, action, record.get("summary") or record.get("title") or title, record=record)

    def create_event(self, uid: str, summary: str, start, end, tentative: bool = False, repeat: dict | None = None) -> dict:
        return self._write("event", "created", summary,
                           lambda: self.calendar.create(single_event(uid, summary, start, end, tentative, repeat)))

    def _mutation(self, operation_id, kind, action, identity, changes, etag, read, write):
        """Apply an etag-checked record edit once, recovering its outcome after a restart."""
        if operation_id is None:
            return self._write(kind, action, "", write)
        values = {k: v.isoformat() if isinstance(v, datetime) else v for k, v in changes.items()}
        previous = self.operations.operation(operation_id)
        if previous:
            value = previous["value"]
            if (value["kind"], value["action"], value["identity"], value["changes"], value["etag"]) != (kind, action, identity, values, etag):
                raise ValueError("This record operation already has different terms")
            if previous["result"]:
                return previous["result"]
            current = read()
            expected = {**value["before"], **values}
            def same(key):
                if key in ("start", "end"):
                    saved, wanted = datetime.fromisoformat(current[key]), datetime.fromisoformat(expected[key])
                    return (saved == wanted or bool(current.get("repeat"))
                            and saved.astimezone(wanted.tzinfo).time() == wanted.time())
                return current.get(key) == expected[key]
            if (action == "deleted" and current is None) or (action == "updated" and current and
                    all(same(k) for k in expected if k != "etag")):
                result = change(True, kind, action, value["before"].get("summary", value["before"].get("title", "")),
                                record=current or value["before"])
                self.operations.complete_operation(operation_id, result)
                return result
            if current is None or current.get("etag") != etag:
                result = change(False, kind, action, "", stale=True, error="That changed since you last looked. Check it and try again.")
                self.operations.complete_operation(operation_id, result)
                return result
        else:
            before = read()
            if before is None or before.get("etag") != etag:
                return change(False, kind, action, "", stale=True, error="That changed since you last looked. Check it and try again.")
            self.operations.operation(operation_id, {"kind": kind, "action": action, "identity": identity,
                "changes": values, "etag": etag, "before": before})
        result = self._write(kind, action, "", write)
        self.operations.complete_operation(operation_id, result)
        return result

    def update_event(self, uid: str, changes: dict, etag: str | None = None, operation_id=None) -> dict:
        return self._mutation(operation_id, "event", "updated", uid, changes, etag,
                              lambda: self.calendar.get(uid), lambda: self.calendar.update(uid, changes, etag))

    def delete_event(self, uid: str, etag: str | None = None, operation_id=None) -> dict:
        return self._mutation(operation_id, "event", "deleted", uid, {}, etag,
                              lambda: self.calendar.get(uid), lambda: self.calendar.delete(uid, etag))

    def create_note(self, title: str, content: str, operation_id: str | None = None) -> dict:
        """Serialize note sends; retry rejected creates and reconcile uncertain sends after restart."""
        with self._note_lock:
            return self._create_note(title, content, operation_id)

    def _create_note(self, title: str, content: str, operation_id: str | None) -> dict:
        if operation_id is None:
            operation_id = uuid.uuid4().hex
        previous = self.operations.operation(operation_id)
        if previous:
            value = previous["value"]
            if (value["title"], value["content"]) != (title, content):
                return change(False, "note", "created", title, error="That change was already made with different details")
            if previous["result"] and not previous["result"].get("retryable"):
                return previous["result"]
            if not previous["result"]:
                return self._recover_note(operation_id, value)
            value = {**value, "before_ids": [n["id"] for n in self.notes.list()]}
            self.operations.retry_operation(operation_id, value)
        else:
            value = {"kind": "note", "title": title, "content": content,
                     "before_ids": [n["id"] for n in self.notes.list()]}
            self.operations.operation(operation_id, value)
        result = self._write("note", "created", title, lambda: self.notes.create(title, content))
        if result.get("retryable"):
            self.operations.complete_operation(operation_id, result)
            return result
        if result["saved"] and result["record"]["id"] not in value["before_ids"]:
            self.operations.complete_operation(operation_id, result)
            return result
        return self._recover_note(operation_id, value)

    def _recover_note(self, operation_id: str, value: dict) -> dict:
        matches = [n for n in self.notes.list() if n["id"] not in value["before_ids"] and n["title"] == value["title"]]
        matches = [self.notes.get(n["id"]) for n in matches]
        matches = [n for n in matches if n["content"] == value["content"]]
        if len(matches) == 1:
            result = change(True, "note", "created", value["title"], record=matches[0])
            self.operations.complete_operation(operation_id, result)
            return result
        return change(False, "note", "created", value["title"], pending_outcome=True,
                      error="That change is still being saved. Don't add it again.")

    def update_note(self, note_id: int, content: str, etag: str | None = None, operation_id=None) -> dict:
        return self._mutation(operation_id, "note", "updated", note_id, {"content": content}, etag,
                              lambda: self.notes.find(note_id), lambda: self.notes.update(note_id, content, etag))

    def delete_note(self, note_id: int, etag: str | None = None, operation_id=None) -> dict:
        return self._mutation(operation_id, "note", "deleted", note_id, {}, etag,
                              lambda: self.notes.find(note_id), lambda: self.notes.delete(note_id, etag))

    def set_rule(self, preference: dict, revision: int, firm_wording: bool = False) -> dict:
        """Saves a wish at once; a must-have change, or any rule the owner worded firmly, comes back pending,
        with `confirm` to pass to ask()."""
        preference = preferences.normalize_value({**preference, "source": "explicit"}, self.domains)
        store = preferences.load(self.preferences_path)
        before = preferences.current(store, preference["id"])
        if firm_wording or needs_confirmation(preference, before):
            try:
                preferences.updated_list(store, preference, self.domains)
            except preferences.PreferenceError as exc:
                return change(False, "rule", "set", preference["text"], error=str(exc))
            return change(False, "rule", "set", preference["text"], pending=True,
                          confirm={"preference": preference, "before": before})
        return self._write("rule", "set", preference["text"], lambda: {
            **rule_record(preference),
            "revision": preferences.save(self.preferences_path, preference, revision, self.domains)["revision"]})

    def remove_rule(self, rule_id: str, revision: int) -> dict:
        store = preferences.load(self.preferences_path)
        before = preferences.current(store, rule_id)
        if before is None:
            return change(False, "rule", "removed", rule_id, error=f"no rule {rule_id}")
        if before["kind"] == "hard":
            return change(False, "rule", "removed", before["text"], pending=True,
                          confirm={"preference": None, "before": before})
        return self._write("rule", "removed", before["text"], lambda: {
            **rule_record(before),
            "revision": preferences.save(self.preferences_path, None, revision, self.domains, remove=rule_id)["revision"]})

    async def ask(self, pending: dict) -> str:
        """Starts the confirmation thread for a pending must-have change; returns its thread id."""
        thread_id = uuid.uuid4().hex[:12]
        await self.confirmations.ainvoke({"change": pending["confirm"]}, {"configurable": {"thread_id": thread_id}})
        return thread_id

    def _apply_confirmed(self, confirm: dict) -> dict:
        """Saves a confirmed change if the stored rule is still the one the owner was shown."""
        preference, before = confirm["preference"], confirm["before"]
        target = preference or before
        store = preferences.load(self.preferences_path)
        stored = preferences.current(store, target["id"])
        action = "set" if preference else "removed"
        if stored == preference:  # already applied: this step ran again after a restart
            return change(True, "rule", action, target["text"], record=rule_record(target))
        if stored != before:
            return change(False, "rule", action, target["text"], error="It changed after you were asked")
        try:
            preferences.save(self.preferences_path, preference, store["revision"], self.domains,
                             remove=None if preference else before["id"])
        except preferences.PreferenceError as exc:
            return change(False, "rule", action, target["text"], error=str(exc))
        return change(True, "rule", action, target["text"], record=rule_record(target))

    async def pending_confirmations(self) -> list[dict]:
        """Must-have changes waiting for the owner, oldest first."""
        threads = {c.config["configurable"]["thread_id"] async for c in self.checkpointer.alist(None)}
        pending = []
        for tid in threads:  # read each state after the listing ends: the saver's connection is not shared
            state = await self.confirmations.aget_state({"configurable": {"thread_id": tid}})
            if state.next == ("ask",):
                pending.append({"thread_id": tid, "created_at": state.created_at, **state.values["change"]})
        return sorted(pending, key=lambda p: p["created_at"])

    async def resolve(self, thread_id: str, choice: str) -> dict | None:
        """Applies the owner's Confirm or Cancel; returns the outcome, or None if nothing was waiting."""
        if choice not in CHOICES:
            return None
        config = {"configurable": {"thread_id": thread_id}}
        if (await self.confirmations.aget_state(config)).next != ("ask",):
            return None
        outcome = (await self.confirmations.ainvoke(Command(resume=choice), config))["outcome"]
        if outcome.get("cancelled"):
            confirm = (await self.confirmations.aget_state(config)).values["change"]
            target = confirm["preference"] or confirm["before"]
            return change(False, "rule", "cancelled", target["text"])
        return outcome

    async def after(self, changes: list[dict]) -> list[str]:
        """Tells affected groups after a saved evaluation input changes; returns one line per group."""
        if any(c["evaluation_input"] for c in changes):
            return await self.notifier.context_changed()
        return []

    def after_soon(self, changes: list[dict]):
        """`after()` for a screen that shows no notices: returns at once and the groups are checked in the background."""
        if any(c["evaluation_input"] for c in changes):
            self.notifier.request_check()
