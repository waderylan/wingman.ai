"""Group coordination lifecycle (tech spec sections 11 and 12).

Every operation reads, decides, and writes in one Firestore transaction. A transition and
the outbox records for the work it creates are written together; the caller enqueues the
returned operation IDs after the transaction commits.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from google.cloud.firestore import AsyncClient, AsyncTransaction, async_transactional
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.proposals import term_errors

TERMINAL_STATES = ("Agreed", "Blocked", "Closed")
REEVALUATED_STATES = ("Evaluating", "AwaitingOwners", "Agreed")
MAX_CONTEXT_REQUESTS_PER_HOUR = 10


class Conflict(Exception):
    """The request does not match current state (stale version, wrong state, or not permitted)."""


class RateLimited(Exception):
    pass


def terms_digest(terms: dict) -> str:
    return hashlib.sha256(json.dumps(terms, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Plan:
    transitions: list[tuple[str, str, str]] = field(default_factory=list)
    new_option: dict | None = None
    recheck: bool = False
    blocker: str | None = None
    agreed: bool = False
    counts_round: bool = True


def _names(members: list[dict]) -> str:
    return " and ".join(m["name"] for m in members)


def _categories(evaluations: dict, members: list[dict]) -> str:
    found = sorted({r["category"] + (f" on {r['field']}" if r.get("field") else "")
                    for m in members for r in evaluations[m["agent_id"]]["reasons"]})
    return ", ".join(found) or "no reason shared"


def plan_next(group: dict, evaluations: dict, rechecks: dict, decisions: dict) -> Plan | None:
    """Decides the next step from the inputs recorded for the current proposal; None means keep waiting."""
    required = [m for m in group["members"] if m["required"]]
    state, version = group["state"], group["current_version"]
    if state == "Evaluating":
        if any(m["agent_id"] not in evaluations for m in required):
            return None
        objecting = [m for m in required if evaluations[m["agent_id"]]["verdict"] == "objection"]
        if objecting:
            return revise(group, state, f"version {version}: objection from {_names(objecting)} "
                                        f"({_categories(evaluations, objecting)})")
        return Plan(transitions=[(state, "AwaitingOwners",
                                  f"version {version}: no objection from any representative; "
                                  f"waiting for decisions from {_names(required)}")])
    if state == "AwaitingOwners":
        rejecting = [m for m in required if decisions.get(m["owner_id"], {}).get("decision") == "reject"]
        if rejecting:
            return revise(group, state, f"version {version}: rejected by {_names(rejecting)}")
        if any(decisions.get(m["owner_id"], {}).get("decision") != "approve" for m in required):
            return None
        if not group.get("rechecking"):
            return Plan(recheck=True)
        if any(m["agent_id"] not in rechecks for m in required):
            return None
        objecting = [m for m in required if rechecks[m["agent_id"]]["verdict"] == "objection"]
        if objecting:
            return revise(group, state, f"version {version}: freshness check found an objection from "
                                        f"{_names(objecting)} ({_categories(rechecks, objecting)})")
        return Plan(transitions=[(state, "Agreed", f"version {version}: approved by {_names(required)}; "
                                                   "freshness checks found no objection")], agreed=True)
    return None


def revise(group: dict, from_state: str, cause: str) -> Plan:
    remaining = [o for o in group["options"] if o["id"] not in group["tried_options"]]
    if group["round"] >= group["limits"]["max_revision_rounds"]:
        blocker = (f"Out of revision rounds. The limit of {group['limits']['max_revision_rounds']} revision rounds "
                   "is reached.")
    elif not remaining:
        blocker = ("No option works for every required member. No supplied option is acceptable to all of them; "
                   "this does not show that no acceptable option exists, and a required member can supply another.")
    else:
        option = remaining[0]
        return Plan(transitions=[(from_state, "Revising", cause),
                                 ("Revising", "Evaluating", f"version {group['current_version'] + 1} from supplied "
                                                            f"option {option['id']} to resolve: {cause}")],
                    new_option=option)
    return Plan(transitions=[(from_state, "Blocked", f"{cause}. {blocker}")], blocker=blocker)


def reevaluate(group: dict, proposal: dict, cause: str) -> Plan:
    """A new version with the current terms, so earlier evaluations and approvals no longer count."""
    state, version = group["state"], group["current_version"]
    if group["round"] >= group["limits"]["max_revision_rounds"]:
        blocker = (f"Out of revision rounds. The limit of {group['limits']['max_revision_rounds']} revision rounds "
                   "is reached.")
        return Plan(transitions=[(state, "Blocked", f"{cause}. {blocker}")], blocker=blocker)
    return Plan(transitions=[(state, "Revising", cause),
                             ("Revising", "Evaluating", f"version {version + 1} re-evaluates the terms of version "
                                                        f"{version}; decisions on version {version} no longer count")],
                new_option={"id": proposal["option_id"], "terms": proposal["terms"]})


class Lifecycle:
    def __init__(self, db: AsyncClient):
        self.db = db

    def group_ref(self, group_id: str):
        return self.db.collection("groups").document(group_id)

    async def _load(self, tx: AsyncTransaction, group_id: str) -> tuple[dict, dict, dict, dict]:
        group_snap = await self.group_ref(group_id).get(transaction=tx)
        if not group_snap.exists:
            raise Conflict("no such group")
        group = group_snap.to_dict()
        evaluations, rechecks, decisions = {}, {}, {}
        proposal_id = group.get("current_proposal_id")
        if proposal_id:
            where = FieldFilter("proposal_id", "==", proposal_id)
            for snap in await self.group_ref(group_id).collection("evaluations").where(filter=where).get(transaction=tx):
                record = snap.to_dict()
                if not record.get("late"):
                    (rechecks if record["purpose"] == "recheck" else evaluations)[record["agent_id"]] = record
            for snap in await self.group_ref(group_id).collection("decisions").where(filter=where).get(transaction=tx):
                decisions[snap.get("owner_id")] = snap.to_dict()
        return group, evaluations, rechecks, decisions

    def _event(self, tx: AsyncTransaction, group: dict, text: str, kind: str, **extra):
        group["event_seq"] = group.get("event_seq", 0) + 1
        ref = self.group_ref(group["id"]).collection("events").document(f"{group['event_seq']:06d}")
        tx.set(ref, {"seq": group["event_seq"], "at": now(), "kind": kind, "text": text, **extra})

    def _apply(self, tx: AsyncTransaction, group: dict, plan: Plan) -> list[str]:
        ops: list[str] = []
        for from_state, to_state, cause in plan.transitions:
            group["state"] = to_state
            self._event(tx, group, cause, "transition", from_state=from_state, to_state=to_state)
        proposals = self.group_ref(group["id"]).collection("proposals")
        if plan.new_option:
            old_id = group.get("current_proposal_id")
            if old_id:
                tx.update(proposals.document(old_id), {"status": "superseded"})
                group["round"] += plan.counts_round
            version = group["current_version"] + 1
            proposal_id = f"{group['id']}-v{version}"
            terms = plan.new_option["terms"]
            tx.set(proposals.document(proposal_id), {
                "id": proposal_id, "version": version, "option_id": plan.new_option["id"], "terms": terms,
                "terms_digest": terms_digest(terms), "predecessor_id": old_id, "status": "current",
                "created_at": now()})
            group.update(current_proposal_id=proposal_id, current_version=version, rechecking=False, blocker=None,
                         tried_options=group["tried_options"] + [plan.new_option["id"]])
            ops += self._outbox(tx, group, "evaluate")
        if plan.recheck:
            group["rechecking"] = True
            self._event(tx, group, f"version {group['current_version']}: all required owners approved; "
                                   "requesting freshness checks from every representative", "recheck")
            ops += self._outbox(tx, group, "recheck")
        if plan.blocker:
            group["blocker"] = plan.blocker
        if plan.agreed:
            tx.update(proposals.document(group["current_proposal_id"]), {"status": "agreed", "agreed_at": now()})
        return ops

    def _outbox(self, tx: AsyncTransaction, group: dict, purpose: str) -> list[str]:
        ops = []
        for member in group["members"]:
            if not member["required"]:
                continue
            op_id = f"{group['current_proposal_id']}.{purpose}.{member['agent_id']}"
            tx.set(self.db.collection("outbox").document(op_id), {
                "group_id": group["id"], "agent_id": member["agent_id"], "name": member["name"],
                "proposal_id": group["current_proposal_id"], "proposal_version": group["current_version"],
                "purpose": purpose, "status": "pending", "attempts": 0, "polls": 0, "task_id": None,
                "message_id": None, "lease_until": None, "last_error": None, "created_at": now()})
            ops.append(op_id)
        return ops

    def _save_group(self, tx: AsyncTransaction, group: dict):
        group["revision"] = group.get("revision", 0) + 1
        group["updated_at"] = now()
        tx.set(self.group_ref(group["id"]), group)

    async def start(self, group_id: str, owner_id: str) -> list[str]:
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            organizer = next((m for m in group["members"] if m["role"] == "organizer"), None)
            if not organizer or organizer["owner_id"] != owner_id:
                raise Conflict("only the organizer can start this group")
            if group["state"] != "Draft":
                raise Conflict(f"group is {group['state']}, not Draft")
            invalid = {o["id"]: term_errors(group["proposal_fields"], o["terms"]) for o in group["options"]}
            if any(invalid.values()):
                raise Conflict(f"supplied options do not match the proposal fields: {invalid}")
            first = group["options"][0]
            plan = Plan(transitions=[("Draft", "Gathering", f"{organizer['name']} started the group"),
                                     ("Gathering", "Evaluating", f"all required members have joined; version 1 "
                                                                 f"from supplied option {first['id']}")],
                        new_option=first)
            ops = self._apply(tx, group, plan)
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_evaluation(self, op_id: str, evaluation: dict, task_id: str, context_id: str) -> list[str]:
        @async_transactional
        async def run(tx: AsyncTransaction):
            op_ref = self.db.collection("outbox").document(op_id)
            op = (await op_ref.get(transaction=tx)).to_dict()
            if op["status"] != "pending":
                return []
            group, evaluations, rechecks, decisions = await self._load(tx, op["group_id"])
            current = (op["proposal_id"] == group.get("current_proposal_id") and group["state"] not in TERMINAL_STATES
                       and (op["purpose"] == "recheck") == bool(group.get("rechecking")))
            record = {"agent_id": op["agent_id"], "proposal_id": op["proposal_id"],
                      "proposal_version": op["proposal_version"], "purpose": op["purpose"],
                      "verdict": evaluation["verdict"], "reasons": evaluation["reasons"],
                      "grant_revision": evaluation["grant_revision"],
                      "context_revision": evaluation["context_revision"], "message_id": evaluation["message_id"],
                      "a2a_task_id": task_id, "a2a_context_id": context_id, "received_at": now(),
                      "late": not current}
            tx.set(self.group_ref(group["id"]).collection("evaluations").document(op_id), record)
            tx.update(op_ref, {"status": "done", "lease_until": None})
            reasons = ", ".join(r["category"] + (f" on {r['field']}" if r.get("field") else "")
                                for r in evaluation["reasons"])
            label = "freshness check" if op["purpose"] == "recheck" else "evaluation"
            self._event(tx, group, f"{label} from {op['name']}'s representative on version "
                                   f"{op['proposal_version']}: {evaluation['verdict']}"
                                   + (f" ({reasons})" if reasons else "") + ("" if current else " [late; history only]"),
                        "evaluation")
            ops: list[str] = []
            if current:
                (rechecks if op["purpose"] == "recheck" else evaluations)[op["agent_id"]] = record
                plan = plan_next(group, evaluations, rechecks, decisions)
                if plan:
                    ops = self._apply(tx, group, plan)
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_decision(self, group_id: str, owner_id: str, body: dict) -> list[str]:
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, evaluations, rechecks, decisions = await self._load(tx, group_id)
            member = next((m for m in group["members"] if m["owner_id"] == owner_id and m["required"]), None)
            if member is None:
                raise Conflict("not a required member of this group")
            existing = decisions.get(owner_id)
            if existing and existing["proposal_id"] == body["proposal_id"]:
                if existing["operation_id"] == body["operation_id"]:
                    return []
                raise Conflict("a decision on this version is already recorded")
            proposal = (await self.group_ref(group_id).collection("proposals")
                        .document(body["proposal_id"]).get(transaction=tx)).to_dict() or {}
            evaluation = evaluations.get(member["agent_id"])
            if (group["state"] != "AwaitingOwners" or group.get("rechecking")
                    or body["proposal_id"] != group.get("current_proposal_id")
                    or body["proposal_version"] != proposal.get("version")
                    or body["terms_digest"] != proposal.get("terms_digest")
                    or evaluation is None or body["evaluation_id"] != evaluation["message_id"]):
                raise Conflict("review needed: these terms are no longer awaiting your decision")
            decision = {"owner_id": owner_id, "group_id": group_id, "proposal_id": body["proposal_id"],
                        "proposal_version": proposal["version"], "terms_digest": proposal["terms_digest"],
                        "evaluation_id": body["evaluation_id"], "decision": body["decision"],
                        "operation_id": body["operation_id"], "at": now()}
            tx.set(self.group_ref(group_id).collection("decisions").document(f"{body['proposal_id']}.{owner_id}"),
                   decision)
            verb = "approved" if body["decision"] == "approve" else "rejected"
            self._event(tx, group, f"{member['name']} {verb} version {proposal['version']} on their approvals page",
                        "decision")
            decisions[owner_id] = decision
            plan = plan_next(group, evaluations, rechecks, decisions)
            ops = self._apply(tx, group, plan) if plan else []
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def record_delivery_failure(self, op_id: str, error: str, permanent: bool) -> float | None:
        """Returns the retry delay in seconds, or None when the dispatch gave up."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            op_ref = self.db.collection("outbox").document(op_id)
            op = (await op_ref.get(transaction=tx)).to_dict()
            if op["status"] != "pending":
                return None
            group, *_ = await self._load(tx, op["group_id"])
            attempts = op["attempts"] + 1
            limit = group["limits"]["max_delivery_attempts"]
            gave_up = permanent or attempts >= limit
            delay = None if gave_up else 10.0 * 3 ** (attempts - 1)
            tx.update(op_ref, {"status": "failed" if gave_up else "pending", "attempts": attempts, "polls": 0,
                               "task_id": None, "lease_until": None, "last_error": error})
            text = f"delivery to {op['name']}'s representative failed (attempt {attempts} of {limit}): {error}"
            self._event(tx, group, text + ("" if gave_up else f"; retrying in {delay:.0f} s"), "delivery")
            current = op["proposal_id"] == group.get("current_proposal_id") and group["state"] not in TERMINAL_STATES
            if gave_up and current:
                blocker = (f"{op['name']}'s agent is not answering. Its last error: {error}. {op['name']} remains a "
                           "required member; silence is not approval.")
                self._apply(tx, group, Plan(transitions=[(group["state"], "Blocked", blocker)], blocker=blocker))
            self._save_group(tx, group)
            return delay
        return await run(self.db.transaction())

    async def record_context_change(self, group_id: str, owner_id: str, body: dict) -> tuple[list[str], str]:
        """Handles a ContextChanged from a member's representative; returns new work and a short outcome."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, evaluations, rechecks, _ = await self._load(tx, group_id)
            member = next((m for m in group["members"] if m["owner_id"] == owner_id and m["required"]), None)
            if member is None:
                raise Conflict("not a required member of this group")
            own = rechecks.get(member["agent_id"]) or evaluations.get(member["agent_id"])
            if (group["state"] not in REEVALUATED_STATES or body["proposal_id"] != group.get("current_proposal_id")
                    or own is None or own["context_revision"] == body["context_revision"]):
                return [], f"No evaluation of the current version (version {group['current_version']}) is affected."
            if group["state"] == "Agreed":
                group["reopen_requests"] = {**group.get("reopen_requests", {}), owner_id: group["current_proposal_id"]}
                self._event(tx, group, f"{member['name']}'s representative reported that its evaluation inputs changed "
                                       f"after agreement on version {group['current_version']}; the agreement stands "
                                       f"unless {member['name']} confirms reopening", "reopen")
                self._save_group(tx, group)
                return [], ("This conflicts with an agreed plan. The agreement stands until you confirm reopening "
                            "on your Decisions page.")
            return await self._reevaluate(tx, group, f"version {group['current_version']}: {member['name']}'s "
                                                     "representative reported that its evaluation inputs changed")
        return await run(self.db.transaction())

    async def _reevaluate(self, tx: AsyncTransaction, group: dict, cause: str) -> tuple[list[str], str]:
        proposal = (await self.group_ref(group["id"]).collection("proposals")
                    .document(group["current_proposal_id"]).get(transaction=tx)).to_dict()
        ops = self._apply(tx, group, reevaluate(group, proposal, cause))
        self._save_group(tx, group)
        return ops, f"The group is re-evaluating as version {group['current_version']}." if ops else \
            f"The group is Blocked: {group['blocker']}"

    async def reopen(self, group_id: str, owner_id: str, confirmed: bool) -> tuple[list[str], str]:
        """The owner whose inputs changed after Agreed confirms reopening the group, or keeps the agreed plan."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            requests = group.get("reopen_requests", {})
            if group["state"] != "Agreed" or requests.get(owner_id) != group["current_proposal_id"]:
                raise Conflict("no agreed plan is waiting for your decision to reopen it")
            member = next(m for m in group["members"] if m["owner_id"] == owner_id)
            group["reopen_requests"] = {k: v for k, v in requests.items() if k != owner_id}
            version = group["current_version"]
            if confirmed:
                return await self._reevaluate(tx, group, f"version {version}: {member['name']} confirmed reopening "
                                                         "the agreed plan after their inputs changed")
            self._event(tx, group, f"{member['name']} kept the agreed plan (version {version})", "reopen")
            self._save_group(tx, group)
            return [], f"The agreed plan (version {version}) stands."
        return await run(self.db.transaction())

    async def resume(self, group_id: str, owner_id: str, supplied: dict | None) -> list[str]:
        """A required member resumes a Blocked group with a supplied option, or with the current terms."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            member = next((m for m in group["members"] if m["owner_id"] == owner_id and m["required"]), None)
            if member is None:
                raise Conflict("not a required member of this group")
            if group["state"] != "Blocked":
                raise Conflict(f"group is {group['state']}, not Blocked")
            option = supplied
            if option is None:
                if not group.get("current_proposal_id"):
                    raise Conflict("no current proposal to evaluate again; supply an option")
                proposal = (await self.group_ref(group_id).collection("proposals")
                            .document(group["current_proposal_id"]).get(transaction=tx)).to_dict()
                option = {"id": proposal["option_id"], "terms": proposal["terms"]}
            else:
                errors = term_errors(group["proposal_fields"], option["terms"])
                known = next((o for o in group["options"] if o["id"] == option["id"]), None)
                if errors:
                    raise Conflict(f"the option does not match the proposal fields: {errors}")
                if known and known["terms"] != option["terms"]:
                    raise Conflict(f"option {option['id']} is already supplied with other terms")
                if not known:
                    group["options"] = group["options"] + [option]
            plan = Plan(transitions=[("Blocked", "Evaluating", f"{member['name']} resumed the group; version "
                                                               f"{group['current_version'] + 1} from supplied option "
                                                               f"{option['id']}")],
                        new_option=option, counts_round=False)
            ops = self._apply(tx, group, plan)
            self._save_group(tx, group)
            return ops
        return await run(self.db.transaction())

    async def admit_context_request(self, group_id: str, owner_id: str, body: dict) -> dict:
        """Checks membership, the target, the field, and the asker's rate; stores the request as sent."""
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            asker = next((m for m in group["members"] if m["owner_id"] == owner_id), None)
            target = next((m for m in group["members"] if m["owner_id"] == body["member"]), None)
            if asker is None or group["state"] in ("Draft", "Closed"):
                raise Conflict("not a member of this group, or the group is not running")
            if target is None or target is asker:
                raise Conflict("the request must name another member of this group")
            if body.get("field") and body["field"] not in {f["name"] for f in group["proposal_fields"]}:
                raise Conflict(f"{body['field']} is not a proposal field of this group")
            requests = self.group_ref(group_id).collection("context_requests")
            asked = await requests.where(filter=FieldFilter("asker_id", "==", owner_id)).get(transaction=tx)
            if sum(r.get("at") > now() - timedelta(hours=1) for r in asked) >= MAX_CONTEXT_REQUESTS_PER_HOUR:
                raise RateLimited(f"at most {MAX_CONTEXT_REQUESTS_PER_HOUR} context requests per hour per member")
            record = {"id": uuid.uuid4().hex, "asker_id": owner_id, "asker": asker["name"], "member": target["name"],
                      "agent_id": target["agent_id"], "item": body["item"], "field": body.get("field"),
                      "window_start": body.get("window_start"), "window_end": body.get("window_end"),
                      "status": "sent", "answer": None, "reason": None, "at": now()}
            tx.set(requests.document(record["id"]), record)
            return record
        return await run(self.db.transaction())

    async def record_context_outcome(self, group_id: str, record: dict, status: str, answer: dict | None,
                                     reason: str | None):
        @async_transactional
        async def run(tx: AsyncTransaction):
            group, *_ = await self._load(tx, group_id)
            tx.update(self.group_ref(group_id).collection("context_requests").document(record["id"]),
                      {"status": status, "answer": answer, "reason": reason, "answered_at": now()})
            asked = record["item"] + (f" on {record['field']}" if record["field"] else "")
            result = {"answered": "answered", "refused": f"refused ({reason})",
                      "unavailable": f"no answer ({reason})"}[status]
            self._event(tx, group, f"{record['asker']} asked {record['member']}'s representative for {asked}: {result}",
                        "context_request")
            self._save_group(tx, group)
        await run(self.db.transaction())
