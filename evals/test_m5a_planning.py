"""A failed authoritative inspection must remain a started failed evaluation run."""

import argparse
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import tempfile
import unittest
import httpx
from pathlib import Path
from unittest.mock import patch

from experiments import m5a_planning as runner


class StartedFailureAccounting(unittest.TestCase):
    def test_partial_usage_keeps_each_known_component_and_counts_missing_ones(self):
        calls = [
            {"prompt_tokens": 1000, "completion_tokens": None},
            {"prompt_tokens": None, "completion_tokens": 90},
            {"prompt_tokens": 40, "completion_tokens": 5},
            {"prompt_tokens": 0, "completion_tokens": 0},
            {},
        ]
        raw = {f"model_calls/{index}": {"group_id": "g", "usage": call,
                    "reservation_tokens": 99999} for index, call in enumerate(calls)}
        raw["model_calls/unrelated"] = {"group_id": "other", "usage": {"prompt_tokens": 5000}}
        usage = runner.usage_summary({"group_id": "g", "owners": {}}, raw)
        self.assertEqual(usage["physical_attempts"], 5)
        self.assertEqual(usage["known_input_tokens"], 1040)
        self.assertEqual(usage["known_output_tokens"], 95)
        self.assertEqual(usage["unknown_usage_attempts"], 3)
        self.assertEqual(usage["missing_input_usage_attempts"], 2)
        self.assertEqual(usage["missing_output_usage_attempts"], 2)
        alternate = runner.usage_summary({"group_id": "g", "owners": {}}, {
            "model_calls/alternate": {"group_id": "g", "usage": {"input_tokens": 1000}}})
        self.assertEqual(alternate["known_input_tokens"], 1000)
        self.assertEqual(alternate["known_output_tokens"], 0)
        self.assertEqual(alternate["missing_output_usage_attempts"], 1)

        from evals.suite.report import tokens
        summary = tokens(calls)
        self.assertEqual(summary["prompt_tokens"], 1040)
        self.assertEqual(summary["completion_tokens"], 95)
        self.assertEqual(summary["unknown_usage"], 3)
        self.assertEqual(summary["missing_input_usage"], 2)
        self.assertEqual(summary["missing_output_usage"], 2)
        from evals.suite.planning import calls_summary
        planning_usage = calls_summary(calls)
        self.assertEqual(planning_usage["prompt_tokens"], 1040)
        self.assertEqual(planning_usage["completion_tokens"], 95)
        self.assertEqual(planning_usage["unknown_usage"], 3)
        self.assertEqual(planning_usage["missing_input_usage"], 2)
        self.assertEqual(planning_usage["missing_output_usage"], 2)

    def test_current_singleton_priority_has_no_independent_executable_effect(self):
        group = {"proposal_fields": [{"name": "option", "type": "enum", "values": ["in_person", "video_call"]}],
            "request_fields": [{"name": "options", "type": "list", "choices_for": "option"}],
            "request": {"values": {"options": ["in_person"]}}}
        previous = {"action": "strategy", "targets": [], "reason": "first", "steps": [
            {"action": "propose", "depends_on": [], "ask": None, "success": "installed", "proposal": {
                "base_version": 1, "preserve": [], "change": [], "choice_priority": [],
                "time_source": {"kind": "request_window", "references": []}, "limit_sources": []}}]}
        revised = deepcopy(previous)
        revised["steps"][0]["proposal"]["choice_priority"] = [{"field": "option", "values": ["in_person"]}]
        stored = deepcopy((group, previous, revised))
        self.assertEqual(runner.executable_strategy(previous, group), runner.executable_strategy(revised, group))
        self.assertEqual((group, previous, revised), stored)
        self.assertNotEqual(runner.executable_strategy(previous, {}), runner.executable_strategy(revised, {}))
        for supplied in (None, []):
            with self.subTest(enum_fallback=supplied):
                fallback = deepcopy(group)
                fallback["request"]["values"] = {} if supplied is None else {"options": supplied}
                fallback["proposal_fields"][0]["values"] = ["in_person"]
                self.assertEqual(runner.executable_strategy(previous, fallback), runner.executable_strategy(revised, fallback))
        current = deepcopy(group)
        current["request"]["values"]["options"] = ["video_call"]
        self.assertNotEqual(runner.executable_strategy(previous, current), runner.executable_strategy(revised, current))
        multiple = deepcopy(group)
        multiple["request"]["values"]["options"] = ["in_person", "video_call"]
        self.assertNotEqual(runner.executable_strategy(previous, multiple), runner.executable_strategy(revised, multiple))
        priced = {"proposal_fields": [{"name": "option", "type": "string"}],
            "request_fields": [{"name": "places", "type": "list", "choices_for": "option", "prices": "amount"}],
            "request": {"values": {"places": [{"value": "in_person", "price": None}]}}}
        self.assertEqual(runner.executable_strategy(previous, priced), runner.executable_strategy(revised, priced))
        ordered = deepcopy(revised)
        ordered["steps"][0]["proposal"]["choice_priority"][0]["values"] = ["video_call", "in_person"]
        self.assertNotEqual(runner.executable_strategy(revised, multiple), runner.executable_strategy(ordered, multiple))
        for restriction in ("preserve", "change", "time_source", "dependency", "ask"):
            with self.subTest(restriction=restriction):
                changed = deepcopy(revised)
                proposal = changed["steps"][0]["proposal"]
                if restriction in ("preserve", "change"):
                    proposal[restriction] = ["start"]
                elif restriction == "time_source":
                    proposal["time_source"]["kind"] = "retain"
                elif restriction == "dependency":
                    changed["steps"][0]["depends_on"] = [1]
                else:
                    changed["steps"].insert(0, {"action": "ask", "depends_on": [], "proposal": None,
                        "ask": {"member": "alice", "item": "availability", "field": None}, "success": "answered"})
                self.assertNotEqual(runner.executable_strategy(previous, group), runner.executable_strategy(changed, group))

    def test_observation_retry_is_bounded_and_excludes_auth_and_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            owner = runner.SimulatedOwner.__new__(runner.SimulatedOwner)
            owner.owner = "alice"
            owner.manifest = {"directory": temporary}
            statuses = iter([503, 200, 401, 503, 503, 503, 503])
            seen = []

            def respond(request):
                seen.append((request.method, request.url.path))
                return httpx.Response(next(statuses), json={"state": "checked"})

            owner.http = httpx.Client(base_url="http://isolated", transport=httpx.MockTransport(respond))
            with patch.object(runner.time, "sleep") as sleep:
                self.assertEqual(owner.get("/api/groups/g"), {"state": "checked"})
                self.assertEqual(len(seen), 2)
                with self.assertRaises(httpx.HTTPStatusError):
                    owner.get("/api/me")
                self.assertEqual(len(seen), 3)
                self.assertEqual(owner.send("POST", "/api/groups/g/decide", {}).status_code, 503)
                self.assertEqual(len(seen), 4)
                with self.assertRaises(httpx.HTTPStatusError):
                    owner.get("/api/groups/g")
                self.assertEqual(len(seen), 7)
                self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 1, 2])
            errors = runner.load(Path(temporary) / "manifest.json")["transient_observation_errors"]
            self.assertEqual(len(errors), 4)
            self.assertTrue(all(set(error) == {"owner", "path", "status", "at"} for error in errors))
            self.assertTrue(all(error["owner"] == "alice" and error["status"] == 503 for error in errors))
            owner.http.close()

    def test_unrelated_strategy_trigger_cannot_establish_correction(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        at = lambda seconds: now + timedelta(seconds=seconds)
        raw = {"groups/g": {"members": [{"agent_id": "rep-alice", "owner_id": "alice", "required": True}]}}
        for index, offset in ((1, 0), (2, 8)):
            sid, pid, key = f"s{index}", f"p{index}", f"draft{index}"
            strategy = {"id": sid, "action": "strategy", "request_revision": 1, "created_at": at(offset + 2),
                "source_op_id": f"synth{index}", "model_attempt_ids": [f"model{index}"],
                "predecessor_id": "s1" if index == 2 else None,
                "trigger": {"type": "verification", "id": "s1.verify"} if index == 2 else None,
                "targets": [], "reason": "Evaluate a supplied choice", "steps": [
                    {"action": "propose", "depends_on": [], "success": "installed", "ask": None,
                     "proposal": {"base_version": None if index == 1 else 1, "preserve": [],
                        "change": [] if index == 1 else ["option"], "choice_priority": [],
                        "time_source": {"kind": "request_window", "references": []}, "limit_sources": []}},
                    {"action": "verify", "depends_on": [0], "success": "checked", "ask": None, "proposal": None}]}
            raw[f"groups/g/strategies/{sid}"] = strategy
            proposal = {"id": pid, "terms": {"option": f"Choice {index}"}, "request_revision": 1,
                        "created_at": at(offset + 4), "strategy_id": sid}
            raw[f"groups/g/proposals/{pid}"] = proposal
            raw[f"groups/g/planning_steps/{sid}.propose"] = {"id": f"{sid}.propose", "strategy_id": sid,
                "action": "propose", "status": "done", "claimed_at": at(offset + 3), "proposal_id": pid,
                "attempt_ids": [f"bind{index}"]}
            raw[f"groups/g/planning_steps/{sid}.verify"] = {"id": f"{sid}.verify", "strategy_id": sid,
                "action": "verify", "status": "done", "claimed_at": at(offset + 6), "proposal_id": pid,
                "dependency_ids": [f"{sid}.propose"], "evaluation_ids": [f"eval{index}"],
                "result": {"status": "mismatch" if index == 1 else "passed"}}
            raw[f"groups/g/evaluations/eval{index}"] = {"agent_id": "rep-alice", "proposal_id": pid,
                "purpose": "evaluate", "verdict": "objection" if index == 1 else "acceptable",
                "a2a_task_id": f"task{index}", "message_id": f"eval{index}", "received_at": at(offset + 5)}
            raw[f"outbox/synth{index}"] = {"stage": "synthesis", "status": "done", "group_id": "g",
                "request_revision": 1, "draft_key": key, "model_attempt_ids": [f"model{index}"]}
            raw[f"outbox/bind{index}"] = {"stage": "binding", "strategy_id": sid,
                "request_revision": 1, "draft_key": key}
            raw[f"outbox/eval{index}"] = {"purpose": "evaluate", "proposal_id": pid, "status": "done",
                "task_id": f"task{index}", "agent_id": "rep-alice", "outbound_message": {"terms": proposal["terms"]}}
            raw[f"model_calls/model{index}"] = {"id": f"model{index}", "op_id": f"synth{index}",
                "purpose": "synthesis", "status": "completed", "finished_at": at(offset + 1),
                "output": json.dumps({k: strategy[k] for k in ("action", "steps", "targets", "reason")})}
            raw[f"model_calls/bind{index}"] = {"id": f"bind{index}", "step_id": f"{sid}.propose",
                "purpose": "binding", "status": "completed"}
        self.assertTrue(runner.mechanism_evidence({"group_id": "g"}, raw)["genuine_change_verified"])
        wrong = deepcopy(raw)
        wrong["groups/g/strategies/s2"]["trigger"]["id"] = "other.verify"
        wrong["groups/g/planning_steps/other.verify"] = {"id": "other.verify", "strategy_id": "other",
            "proposal_id": "unrelated", "result": {"status": "mismatch"}}
        self.assertFalse(runner.mechanism_evidence({"group_id": "g"}, wrong)["genuine_change_verified"])

    def test_late_outcomes_remain_joined_to_admitted_intents(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            entries = [
                {"group_id": "g", "attempt_id": "physical", "event": "intent", "at": 1795849201},
                {"group_id": "g", "attempt_id": "physical", "event": "outcome", "at": 1795849220,
                 "prompt_tokens": 10, "completion_tokens": 3},
                {"group_id": "g", "measurement": "adk_events", "evaluation_id": "adk", "event": "adk_intent", "at": 1795849202},
                {"group_id": "g", "measurement": "adk_events", "evaluation_id": "adk", "event": "adk_usage", "event_id": "one",
                 "at": 1795849221, "prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10},
                {"group_id": "g", "measurement": "adk_events", "evaluation_id": "adk", "event": "adk_outcome",
                 "at": 1795849222, "outcome": "completed"},
                {"group_id": "other", "attempt_id": "unrelated", "event": "outcome", "at": 1795849203,
                 "prompt_tokens": 999, "completion_tokens": 999},
                {"group_id": "g", "attempt_id": "later", "event": "intent", "at": 1795849250},
            ]
            (directory / "model_calls.jsonl").write_text("\n".join(json.dumps(e) for e in entries), encoding="utf-8")
            manifest = {"group_id": "g", "started_at": "2026-11-27T23:00:00-08:00", "seconds": 10,
                        "owners": {"alice": {"directory": str(directory)}}}
            usage = runner.usage_summary(manifest, {})
            self.assertEqual(usage["physical_attempts"], 1)
            self.assertEqual(usage["known_input_tokens"], 10)
            self.assertEqual(usage["known_output_tokens"], 3)
            self.assertEqual(usage["unknown_usage_attempts"], 0)
            self.assertEqual(usage["adk_observed_usage_events"], 1)
            self.assertEqual(usage["adk_known_input_tokens"], 8)
            self.assertEqual(usage["adk_known_output_tokens"], 2)
            self.assertEqual(usage["adk_incomplete_evaluations"], 0)

    def test_inspection_error_after_group_creation_stays_in_denominator(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "evals").mkdir()
            document = {"split": "heldout", "cases": [{"id": "independent-case"}]}
            args = argparse.Namespace(cases=Path("frozen.json"), freeze_sha256="frozen", monday="2026-11-30",
                run_id="suite", case=None, runs=1, timeout=1, keep_running=False)

            def started_then_inspection_fails(run_args):
                self.assertRegex(run_args.run_id, r"^[a-zA-Z0-9-]{1,90}$")
                directory = root / "scratch" / "m5a" / run_args.run_id
                directory.mkdir(parents=True)
                runner.save(directory / "manifest.json", {"started_at": "2026-11-27T23:00:00-08:00",
                    "group_id": "real-created-group", "seconds": 12.5})
                raise RuntimeError("authoritative calendar inspection failed")

            with patch.object(runner, "ROOT", root), patch.object(runner, "case_document", return_value=(document, "case-hash")), \
                    patch.object(runner, "source_fingerprint", return_value="frozen"), \
                    patch.object(runner, "run_once", side_effect=started_then_inspection_fails):
                status = runner.suite(args)
            report = runner.load(root / "scratch" / "m5a" / "suite" / "summary.json")
            self.assertEqual(status, 1)
            self.assertEqual(report["started_runs"], 1)
            self.assertEqual(report["recorded_runs"], 1)
            self.assertTrue(all(r["inspection_failed"] and not r["task_passed"]
                                and r["group_id"] == "real-created-group" and r["seconds"] == 12.5
                                for r in report["results"]))


if __name__ == "__main__":
    unittest.main()
