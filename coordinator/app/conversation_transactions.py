"""Durable, payload-bound claims for shared messages across coordinator instances."""

from datetime import timedelta

from google.cloud.firestore import async_transactional

from coordinator.app.lifecycle_rules import Conflict, MembershipBusy, terms_digest


def operation_ref(lifecycle, group_id, message_id):
    return lifecycle.group_ref(group_id).collection("conversation_operations").document(message_id)


async def require_claim(lifecycle, tx, group_id, message_id, generation):
    """Fence all claim-owned mutations, including membership changes, after lease takeover."""
    operation = (await operation_ref(lifecycle, group_id, message_id).get(transaction=tx)).to_dict()
    if (not operation or operation["status"] != "pending" or operation["generation"] != generation
            or not operation.get("lease_until")
            or operation["lease_until"] <= lifecycle._now()):
        raise MembershipBusy("Your message is still being processed. Retry this message.")
    return operation


async def claim(lifecycle, group_id, owner_id, entry, timezone, seconds):
    """Bind a message payload and acquire one expiring execution claim before model work."""
    message_id = entry["id"]
    digest = terms_digest({"text": entry["text"], "timezone": timezone})

    @async_transactional
    async def run(tx):
        group = (await lifecycle.group_ref(group_id).get(transaction=tx)).to_dict()
        if not group:
            raise Conflict("no such group")
        lifecycle._member(group, owner_id)
        ref = operation_ref(lifecycle, group_id, message_id)
        operation = (await ref.get(transaction=tx)).to_dict()
        records = lifecycle.group_ref(group_id).collection("conversation")
        recorded = (await records.document(message_id).get(transaction=tx)).to_dict()
        response = (await records.document(f"{message_id}-reply").get(transaction=tx)).to_dict()
        if ((operation and operation["payload_digest"] != digest)
                or (recorded and recorded["text"] != entry["text"])):
            raise Conflict("this message identifier already belongs to another message")
        if response or (operation and operation["status"] == "done"):
            return {"status": "done", "owner": recorded, "response": response}
        if operation and operation.get("lease_until") and operation["lease_until"] > lifecycle._now():
            return {"status": "busy"}
        membership = (await lifecycle.group_ref(group_id).collection("membership_changes")
                      .document(message_id).get(transaction=tx)).to_dict()
        if membership and membership["owner_id"] != owner_id:
            raise Conflict("this message identifier already belongs to another message")
        generation = operation.get("generation", 0) + 1 if operation else 1
        new_message = recorded is None
        if new_message:
            recorded = lifecycle._append_conversation(tx, group, entry)
        if membership:
            response = lifecycle._append_conversation(tx, group, {
                "id": f"{message_id}-reply", "role": "coordinator", "owner_id": None,
                "name": "Coordinator", "text": membership["text"], "sources": [],
                "operation_id": entry.get("operation_id")})
            lifecycle._save_group(tx, group)
            tx.set(ref, {"owner_id": owner_id, "payload_digest": digest, "status": "done",
                         "generation": generation, "lease_until": None})
            return {"status": "done", "owner": recorded, "response": response}
        if new_message:
            lifecycle._save_group(tx, group)
        tx.set(ref, {"owner_id": owner_id, "payload_digest": digest, "status": "pending",
                     "generation": generation, "lease_until": lifecycle._now() + timedelta(seconds=seconds)})
        return {"status": "claimed", "generation": generation, "owner": recorded}

    return await run(lifecycle.db.transaction())


async def complete(lifecycle, group_id, owner_id, message_id, generation, response):
    """Save a reply and its review draft only while this worker still owns the live claim."""
    @async_transactional
    async def run(tx):
        group = (await lifecycle.group_ref(group_id).get(transaction=tx)).to_dict()
        lifecycle._member(group, owner_id)
        await require_claim(lifecycle, tx, group_id, message_id, generation)
        if response is not None:
            response_saved = lifecycle._append_conversation(tx, group, response)
            lifecycle._save_group(tx, group)
        else:
            response_saved = None
        tx.update(operation_ref(lifecycle, group_id, message_id), {"status": "done", "lease_until": None})
        return response_saved

    return await run(lifecycle.db.transaction())


async def release(lifecycle, group_id, message_id, generation):
    """An interrupted caller releases only its own generation; process death leaves lease recovery."""
    @async_transactional
    async def run(tx):
        ref = operation_ref(lifecycle, group_id, message_id)
        operation = (await ref.get(transaction=tx)).to_dict()
        if operation and operation["status"] == "pending" and operation["generation"] == generation:
            tx.update(ref, {"lease_until": None})

    await run(lifecycle.db.transaction())
