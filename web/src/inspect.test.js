import assert from "node:assert/strict";
import { test } from "node:test";
import { attachCalls, inspectRow } from "./inspect.js";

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
