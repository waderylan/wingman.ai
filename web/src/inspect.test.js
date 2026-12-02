import assert from "node:assert/strict";
import { test } from "node:test";
import { attachCalls, evaluationText, inspectRow, rejectedAnswers } from "./inspect.js";

test("each call sits under the first line its own side wrote after the call ended", () => {
  const coordinator = { role: "coordinator" };
  const mine = { role: "representative", owner_id: "alice" };
  const theirs = { role: "representative", owner_id: "bob" };
  const entries = [
    { id: "joined", at: "2030-01-07T10:00:00Z", actor: coordinator },
    { id: "plan", at: "2030-01-07T10:01:00Z", actor: coordinator },
    { id: "bob-check", at: "2030-01-07T10:02:00Z", actor: theirs },
    { id: "alice-check", at: "2030-01-07T10:03:00Z", actor: mine },
  ];
  const { byEntry, waiting } = attachCalls(entries, {
    coordinator: [{ at: "2030-01-07T10:00:30Z" }, { at: "2030-01-07T10:05:00Z" }],
    representative: [{ at: Date.parse("2030-01-07T10:01:30Z") / 1000 }],
  }, "alice");
  assert.deepEqual(Object.keys(byEntry).sort(), ["alice-check", "plan"]);
  assert.equal(waiting.length, 1);
});

test("a reply cut off at the output cap reads as moved to the backup model", () => {
  const row = inspectRow({ purpose: "binding", model: "m", provider: "p", seconds: 2, status: "failed", cause: "finish_length",
    prompt_tokens: 1200, completion_tokens: 8192, rejected: ["cost_per_person_usd: required"] });
  assert.equal(row.job, "Plan writer");
  assert.equal(row.note, "Cut off, moved to backup");
  assert.equal(row.tokens, "1,200 in, 8,192 out");
  assert.deepEqual(row.reasons, ["cost_per_person_usd: required"]);
});

test("a chat turn sent to the person's agent reads as one row with its raw messages", () => {
  const request = JSON.stringify({ jsonrpc: "2.0", method: "SendMessage" });
  const row = inspectRow({ kind: "a2a", agent: "Dave's agent", seconds: 4.2, status: "TASK_STATE_COMPLETED", request, reply: "{cut off" });
  assert.equal(row.job, "Sent to Dave's agent");
  assert.equal(row.detail, "Completed");
  assert.equal(row.note, "");
  assert.equal(row.seconds, 4.2);
  assert.equal(row.request, JSON.stringify(JSON.parse(request), null, 2));
  assert.equal(row.reply, "{cut off");
  assert.equal(inspectRow({ kind: "a2a", agent: "A", status: "TASK_STATE_FAILED" }).note, "Failed");
});

test("an answer the coordinator could not read shows as a rejected row with its reason", () => {
  const rows = rejectedAnswers([
    { name: "Erin", last_error: "answer rejected: no verdict in the text" },
    { name: "Dave", last_error: "timeout" },
    { name: "Bob", last_error: null },
  ]);
  assert.deepEqual(rows.map(inspectRow), [{ job: "Answer rejected", reasons: ["Erin: no verdict in the text"] }]);
});

test("an evaluation's text answer is shown apart from its fields", () => {
  assert.deepEqual(evaluationText({ verdict: "acceptable", reply_text: "ok" }), { fields: { verdict: "acceptable" }, text: "ok" });
  assert.equal(evaluationText({ verdict: "acceptable" }).text, undefined);
});
