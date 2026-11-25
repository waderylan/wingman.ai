import assert from "node:assert/strict";
import { test } from "node:test";
import { noticeGroup, resultTarget, visibleChatEntry } from "./chat.js";

test("verified chat results link to their exact surviving record", () => {
  const event = { kind: "event", action: "created", record: { uid: "event@personal", start: "2026-11-27T18:00:00-08:00" } };
  const target = new URL(resultTarget(event), "http://alice.localhost:9201");
  assert.equal(target.pathname, "/calendar");
  assert.equal(target.searchParams.get("event"), "event@personal");
  assert.equal(target.searchParams.get("date"), event.record.start);
  assert.equal(resultTarget({ kind: "note", action: "created", record: { id: 12 } }), "/notes/12");
  assert.equal(resultTarget({ kind: "note", action: "deleted", record: { id: 12 } }), "/notes");
  assert.equal(resultTarget({ kind: "rule", record: { preference: { domain: "dinner" } } }), "/rules?type=dinner");
  const ruleTarget = new URL(resultTarget({ kind: "rule", action: "set", record: { id: "dinner budget", domain: "dinner" } }), "http://alice.localhost:9201");
  assert.equal(ruleTarget.searchParams.get("type"), "dinner");
  assert.equal(ruleTarget.searchParams.get("rule"), "dinner budget");
  assert.equal(resultTarget({ kind: "rule", action: "removed", record: { id: "dinner-budget", domain: "dinner" } }), "/rules?type=dinner");
});

test("pending actions remain confirmations and ambiguous group titles never select an arbitrary conversation", () => {
  assert.equal(Boolean(visibleChatEntry({ role: "representative", text: "", changes: [{ pending: true }] })), false);
  assert.equal(Boolean(visibleChatEntry({ role: "representative", text: "", changes: [{ saved: true }] })), true);
  const groups = [{ id: "one", title: "Dinner with Bob" }];
  assert.equal(noticeGroup("Dinner with Bob · re-checking", groups).id, "one");
  assert.equal(noticeGroup("Dinner with Bob · re-checking", [...groups, { id: "two", title: "Dinner with Bob" }]), null);
  assert.equal(noticeGroup("Not sent yet", groups), null);
});
