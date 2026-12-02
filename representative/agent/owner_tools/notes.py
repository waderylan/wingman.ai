"""Owner-authorized notes tools and their model-facing definitions."""

import hashlib
from representative.agent.owner_inputs import named_note
from representative.agent.loop import Tool, ToolInputError
from representative.tools.nextcloud import WriteError
from representative.agent.owner_tools.context import OwnerToolTurn


def notes_tools(turn: OwnerToolTurn) -> list[Tool]:
    writes = turn.writes
    said, turn_id = turn.said, turn.turn_id
    record, operation = turn.record, turn.operation

    def list_notes(_: dict) -> dict:
        return {"notes": writes.notes.list()}

    def read_note(args: dict) -> dict:
        try:
            note = writes.notes.get(int(args.get("note_id")))
        except (TypeError, ValueError):
            raise ToolInputError("note_id must be a number from list_notes")
        except WriteError as exc:
            return {"error": str(exc)}
        turn.records[f"note:{note['id']}"] = note
        turn.state.put("records", {"records": turn.records})
        turn.task["focus"] = {"kind": "note", "id": note["id"]}
        return {k: note[k] for k in ("id", "title", "content", "etag") if k in note}

    def create_note(args: dict) -> dict:
        title, content = str(args.get("title", "")).strip(), str(args.get("content", ""))
        named = named_note(said)
        if named:
            title = named[0]
            if named[1] is not None:
                content = named[1]
        if not title:
            raise ToolInputError("title is required")
        key = hashlib.sha256(f"{title}|{content}".encode()).hexdigest()[:16]
        return record(writes.create_note(title, content, operation_id=f"{turn_id}:note:{key}"))

    def update_note(args: dict) -> dict:
        try:
            note_id = int(args.get("note_id"))
        except (TypeError, ValueError):
            raise ToolInputError("note_id must be a number from list_notes")
        etag = args.get("etag") or turn.records.get(f"note:{note_id}", {}).get("etag")
        if not etag:
            raise ToolInputError("Read this note before changing it; its current revision is required")
        return record(writes.update_note(note_id, str(args.get("content", "")), etag, operation("update_note", args)))

    def delete_note(args: dict) -> dict:
        note_id = int(args["note_id"])
        etag = args.get("etag") or turn.records.get(f"note:{note_id}", {}).get("etag")
        if not etag:
            raise ToolInputError("Read this note before deleting it; its current revision is required")
        return record(writes.delete_note(note_id, etag, operation("delete_note", args)))


    return [
        Tool("list_notes", "List the owner's notes (id and title).", {"type": "object", "properties": {}},
             list_notes),
        Tool("read_note", "Read one note by id.",
             {"type": "object", "required": ["note_id"], "properties": {"note_id": {"type": "integer"}}},
             read_note),
        Tool("create_note", "Create a note.",
             {"type": "object", "required": ["title", "content"],
              "properties": {"title": {"type": "string"}, "content": {"type": "string"}}}, create_note),
        Tool("update_note", "Replace the full content of one note by id. Read it first.",
             {"type": "object", "required": ["note_id", "content"],
              "properties": {"note_id": {"type": "integer"}, "content": {"type": "string"}, "etag": {"type": "string"}}}, update_note),
        Tool("delete_note", "Delete the identified note at the revision you read.",
             {"type": "object", "required": ["note_id"], "properties": {
                 "note_id": {"type": "integer"}, "etag": {"type": "string"}}}, delete_note)
    ]
