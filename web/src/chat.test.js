import assert from "node:assert/strict";
import { test } from "node:test";
import { noticeGroup, resultTarget, visibleChatEntry } from "./chat.js";
import { api, setCsrf } from "./api.js";

test("a bounded chat request preserves its stable operation and credentials when it times out", async (t) => {
  let request;
  t.mock.method(globalThis, "fetch", async (path, options) => {
    request = { path, ...options };
    return await new Promise((resolve, reject) => options.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true }));
  });
  setCsrf("test-csrf");
  await assert.rejects(api("/api/chat", { method: "POST", body: { message: "Status?", operation_id: "stable-message-id" }, timeoutMs: 5 }),
    error => error.status === 0 && error.message.includes("Check for a reply"));
  assert.equal(request.credentials, "same-origin");
  assert.equal(request.headers["X-CSRF-Token"], "test-csrf");
  assert.equal(JSON.parse(request.body).operation_id, "stable-message-id");
  assert.equal(request.signal.aborted, true);
});

test("a saved reply can cancel its stale HTTP request without reporting a timeout", async (t) => {
  t.mock.method(globalThis, "fetch", async (path, options) => await new Promise((resolve, reject) => {
    options.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
  }));
  const controller = new AbortController();
  const pending = api("/api/chat", { signal: controller.signal, timeoutMs: 1000 });
  controller.abort();
  await assert.rejects(pending, error => error.name === "AbortError");
});

test("verified chat results link to their exact surviving record", () => {
  const event = { kind: "event", action: "created", record: { uid: "event@personal", start: "2026-11-27T18:00:00-08:00" } };
  const target = new URL(resultTarget(event), "http://alice.localhost:9201");
  assert.equal(target.pathname, "/calendar");
  assert.equal(target.searchParams.get("event"), "event@personal");
  assert.equal(target.searchParams.get("date"), event.record.start);
  assert.equal(resultTarget({ kind: "note", action: "created", record: { id: 12 } }), "/notes/12");
  assert.equal(resultTarget({ kind: "note", action: "deleted", record: { id: 12 } }), "/notes");
  assert.equal(resultTarget({ kind: "rule", record: { preference: { domain: "plan" } } }), "/rules");
  const ruleTarget = new URL(resultTarget({ kind: "rule", action: "set", record: { id: "dinner budget", domain: "plan" } }), "http://alice.localhost:9201");
  assert.equal(ruleTarget.searchParams.has("type"), false);
  assert.equal(ruleTarget.searchParams.get("rule"), "dinner budget");
  assert.equal(resultTarget({ kind: "rule", action: "removed", record: { id: "dinner-budget", domain: "plan" } }), "/rules");
});

test("pending actions remain confirmations and ambiguous group titles never select an arbitrary conversation", () => {
  assert.equal(Boolean(visibleChatEntry({ role: "representative", text: "", changes: [{ pending: true }] })), false);
  assert.equal(Boolean(visibleChatEntry({ role: "representative", text: "", changes: [{ saved: true }] })), true);
  const groups = [{ id: "one", title: "Dinner with Bob" }];
  assert.equal(noticeGroup("Dinner with Bob · re-checking", groups).id, "one");
  assert.equal(noticeGroup("Dinner with Bob · re-checking", [...groups, { id: "two", title: "Dinner with Bob" }]), null);
  assert.equal(noticeGroup("Not sent yet", groups), null);
});
