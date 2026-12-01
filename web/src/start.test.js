import test, { beforeEach } from "node:test";
import assert from "node:assert/strict";
import { completeStart, getHomeDraft, groupCreationOperation, mergeIntakeDraft, readStart, restoreIntakeComposer, seedInvitees, startDraftKey, startFromHome } from "./start.js";

const values = new Map();
globalThis.sessionStorage = {
  get length() { return values.size; },
  key: (index) => [...values.keys()][index],
  getItem: (key) => values.get(key) ?? null,
  setItem: (key, value) => values.set(key, value),
  removeItem: (key) => values.delete(key),
};
beforeEach(() => values.clear());

test("an interrupted setup replays its original snapshot after edits and browser reload", () => {
  const original = { title: "Original setup", values: { duration_minutes: 60 }, invitees: ["bob"] };
  const first = groupCreationOperation(null, original);
  original.values.duration_minutes = 120;
  original.invitees.push("carol");
  const persisted = JSON.parse(JSON.stringify(first));
  const recovery = groupCreationOperation(persisted, { title: "Later edited setup", values: { duration_minutes: 30 }, invitees: [] });
  assert.equal(recovery.operation_id, first.operation_id);
  assert.deepEqual(recovery.request, { title: "Original setup", values: { duration_minutes: 60 }, invitees: ["bob"] });
  assert.equal(groupCreationOperation({ operation_id: first.operation_id }, original).request, undefined);
});

test("an intake failure restores the sent message only while its composer is empty", () => {
  const pending = { message: "Submitted message", operation_id: "same-pending-operation" };
  const typing = { composer: "Newer unsent message", pending, request: { title: "Keep this draft" } };
  assert.deepEqual(restoreIntakeComposer(typing, pending.message), typing);
  const restored = restoreIntakeComposer({ ...typing, composer: "" }, pending.message);
  assert.equal(restored.composer, pending.message);
  assert.equal(restored.pending.operation_id, pending.operation_id);
  assert.deepEqual(restored.request, typing.request);
});
const tokenOf = (url) => new URL(url, "https://example.test").searchParams.get("start");

test("duplicate Home activation and reload keep one operation and original text out of URLs", () => {
  const message = "  Build a telescope with Bob; borrow the mirror.  ";
  const url = startFromHome("alice", "message", message);
  const first = readStart("alice", tokenOf(url));
  assert.equal(startFromHome("alice", "message", message), url);
  assert.equal(readStart("alice", tokenOf(url)).operation_id, first.operation_id);
  assert.equal(first.message, message);
  assert.equal(new URL(url, "https://example.test").searchParams.size, 1);
  assert.ok(!url.includes("telescope"));
  assert.equal(readStart("bob", first.token), null);
  assert.equal(readStart("alice", "../../anything"), null);
});

test("Home starts preserve the default draft and each separate conversation", () => {
  const existing = { request: { title: "Existing draft" }, turns: [], updatedAt: 1 };
  sessionStorage.setItem("group-draft:alice", JSON.stringify(existing));
  const firstUrl = startFromHome("alice", "plan");
  const firstToken = tokenOf(firstUrl);
  sessionStorage.setItem(startDraftKey("alice", firstToken), JSON.stringify({ request: { title: "Workshop" }, turns: [], updatedAt: 2 }));
  assert.deepEqual(getHomeDraft("alice"), { url: firstUrl, title: "Workshop", at: 2 });
  const secondUrl = startFromHome("alice", "ideas");
  assert.notEqual(firstUrl, secondUrl);
  assert.equal(sessionStorage.getItem("group-draft:alice"), JSON.stringify(existing));
  assert.ok(readStart("alice", firstToken));
  assert.equal(getHomeDraft("bob"), null);
  completeStart("alice", firstToken);
  assert.equal(getHomeDraft("alice").url, "/new");
  assert.notEqual(startFromHome("alice", "plan"), firstUrl);
});

test("unavailable session storage cannot break Home draft lookup", () => {
  const original = globalThis.sessionStorage;
  try {
    globalThis.sessionStorage = { get length() { throw new Error("disabled"); } };
    assert.equal(getHomeDraft("alice"), null);
  } finally { globalThis.sessionStorage = original; }
});

test("starter hydration preserves unsent Form edits and composer", () => {
  const local = { request: { title: "Owner's edited title" }, ready: true, missing: [], date_only: ["earliest"],
    requestDirty: true, composer: "Unsent next message" };
  const reply = { draft_id: "draft1", request: { title: "Model title" }, ready: false, missing: ["People"], date_only: [] };
  const merged = mergeIntakeDraft(local, reply);
  assert.deepEqual(merged.request, local.request);
  assert.equal(merged.ready, true);
  assert.deepEqual(merged.date_only, ["earliest"]);
  assert.equal(merged.composer, local.composer);
  assert.equal(merged.requestDirty, true);
});

test("acknowledged pending baseline adopts the model result after a lost response", () => {
  const pending = { request: { title: "Submitted edit" }, date_only: ["earliest"], operation_id: "operation1" };
  const local = { request: pending.request, ready: false, date_only: pending.date_only, requestDirty: true, pending };
  const reply = { draft_id: "draft1", request: { title: "Model updated submitted edit" }, ready: true, missing: [], date_only: [] };
  const merged = mergeIntakeDraft(local, reply, pending);
  assert.deepEqual(merged.request, reply.request);
  assert.equal(merged.ready, true);
  assert.deepEqual(merged.date_only, []);
  assert.equal(merged.requestDirty, false);
  assert.equal(merged.pending.operation_id, pending.operation_id);
});

test("Form edits after submission survive its response and hydration", () => {
  const pending = { request: { title: "Submitted edit" }, date_only: [], operation_id: "operation1" };
  const local = { request: { title: "Newer local edit", details: "Keep this requirement" }, ready: true,
    date_only: ["latest"], requestDirty: true, pending };
  const reply = { draft_id: "draft1", request: { title: "Model result" }, ready: false, missing: ["People"], date_only: [] };
  const merged = mergeIntakeDraft(local, reply, pending);
  assert.deepEqual(merged.request, local.request);
  assert.deepEqual(merged.date_only, local.date_only);
  assert.equal(merged.requestDirty, true);
  assert.equal(mergeIntakeDraft({ ...local, requestDirty: false }, reply).request, reply.request);
});

test("friends chosen on Home travel with the start and join the new draft once", () => {
  const url = startFromHome("alice", "message", "Dinner", false, ["bob", "carol"]);
  const start = readStart("alice", tokenOf(url));
  assert.deepEqual(start.invitees, ["bob", "carol"]);
  assert.equal(startFromHome("alice", "message", "Dinner", false, ["bob", "carol"]), url);
  assert.notEqual(startFromHome("alice", "message", "Dinner", false, ["bob"]), url);

  const seeded = seedInvitees({ request: null, turns: [] }, start.invitees, "plan");
  assert.deepEqual(seeded.request, { domain: "plan", title: "", values: {}, details: "", invitees: ["bob", "carol"] });
  assert.equal(seeded.requestDirty, true);
  const edited = { ...seeded, request: { ...seeded.request, invitees: ["bob"] } };
  assert.equal(seedInvitees(edited, start.invitees, "plan"), edited);
  const existing = seedInvitees({ request: { domain: "plan", title: "Dinner", values: {}, details: "", invitees: ["dave"] } }, ["bob"], "plan");
  assert.deepEqual(existing.request.invitees, ["dave", "bob"]);
});
