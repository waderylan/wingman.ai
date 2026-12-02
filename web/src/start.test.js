import test, { beforeEach } from "node:test";
import assert from "node:assert/strict";
import { completeStart, editPeople, getHomeDraft, groupCreationBody, groupCreationOperation, mergeIntakeDraft, readStart, restoreIntakeComposer, seedInvitees, startDraftKey, startFromHome } from "./start.js";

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

test("the creation request carries the setup chat id only when there is one", () => {
  const operation = { operation_id: "operation-0001", request: { title: "Dinner", invitees: ["bob"] } };
  assert.deepEqual(groupCreationBody(operation, "draft0001"),
    { title: "Dinner", invitees: ["bob"], operation_id: "operation-0001", draft_id: "draft0001" });
  assert.deepEqual(groupCreationBody(operation, null), { title: "Dinner", invitees: ["bob"], operation_id: "operation-0001" });
  assert.deepEqual(operation.request, { title: "Dinner", invitees: ["bob"] });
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
  const pending = { request: { title: "Submitted edit", invitees: [] }, date_only: ["earliest"], operation_id: "operation1" };
  const local = { request: pending.request, ready: false, date_only: pending.date_only, requestDirty: true, pending };
  const reply = { draft_id: "draft1", request: { title: "Model updated submitted edit", invitees: [] }, ready: true, missing: [], date_only: [] };
  const merged = mergeIntakeDraft(local, reply, pending);
  assert.deepEqual(merged.request, reply.request);
  assert.equal(merged.ready, true);
  assert.deepEqual(merged.date_only, []);
  assert.equal(merged.requestDirty, false);
  assert.equal(merged.pending.operation_id, pending.operation_id);
});

test("Form edits after submission survive its response and hydration", () => {
  const pending = { request: { title: "Submitted edit", invitees: [] }, date_only: [], operation_id: "operation1" };
  const local = { request: { title: "Newer local edit", details: "Keep this requirement", invitees: [] }, ready: true,
    date_only: ["latest"], requestDirty: true, pending };
  const reply = { draft_id: "draft1", request: { title: "Model result", invitees: [] }, ready: false, missing: ["People"], date_only: [] };
  const merged = mergeIntakeDraft(local, reply, pending);
  assert.deepEqual(merged.request, local.request);
  assert.deepEqual(merged.date_only, local.date_only);
  assert.equal(merged.requestDirty, true);
  assert.deepEqual(mergeIntakeDraft({ ...local, requestDirty: false }, reply).request, reply.request);
});

test("friends chosen on Home travel with the start and join the new draft once", () => {
  const url = startFromHome("alice", "message", "Dinner", false, ["bob", "carol"]);
  const start = readStart("alice", tokenOf(url));
  assert.deepEqual(start.invitees, ["bob", "carol"]);
  assert.equal(startFromHome("alice", "message", "Dinner", false, ["bob", "carol"]), url);
  assert.notEqual(startFromHome("alice", "message", "Dinner", false, ["bob"]), url);

  const seeded = seedInvitees({ request: null, turns: [] }, start.invitees, "plan");
  assert.deepEqual(seeded.request, { domain: "plan", title: "", values: {}, details: "", invitees: ["bob", "carol"] });
  assert.equal(seeded.requestDirty, undefined);
  const edited = { ...seeded, request: { ...seeded.request, invitees: ["bob"] } };
  assert.equal(seedInvitees(edited, start.invitees, "plan"), edited);
  const existing = seedInvitees({ request: { domain: "plan", title: "Dinner", values: {}, details: "", invitees: ["dave"] } }, ["bob"], "plan");
  assert.deepEqual(existing.request.invitees, ["dave", "bob"]);
});

// A message is out with this baseline; the reply comes back while the person edits the To line.
const complete = (request) => Boolean(request.title && request.invitees.length);
const lunch = { domain: "plan", title: "Indian lunch", values: { activity: "Indian food" }, details: "", invitees: [] };
const sent = (request = lunch) => ({ message: "indian food lunch with rylan", operation_id: "turn1", request, date_only: [] });
const answer = (invitees, changes, extra = {}) => ({ draft_id: "draft1", request: { ...lunch, values: { activity: "Indian lunch" }, invitees },
  ready: invitees.length > 0, missing: invitees.length ? [] : ["People"], date_only: [], people_changes: changes, ...extra });
const inFlight = (request = lunch) => ({ request, ready: false, missing: ["People"], date_only: [], pending: sent(request), peopleEdits: {} });

test("a person added by hand and by the reply appears once and the review stays ready", () => {
  const local = editPeople(inFlight(), "add", "rylan", "plan", complete);
  const merged = mergeIntakeDraft(local, answer(["rylan"], { add: ["rylan"], remove: [] }), local.pending, complete);
  assert.deepEqual(merged.request.invitees, ["rylan"]);
  assert.equal(merged.ready, true);
  assert.deepEqual(merged.peopleEdits, {});
});

test("a person removed during the turn stays removed while the rest of the reply applies", () => {
  const start = { ...inFlight({ ...lunch, invitees: ["rylan"] }), ready: true, missing: [] };
  const local = editPeople(start, "remove", "rylan", "plan", complete);
  assert.equal(local.ready, false);
  const merged = mergeIntakeDraft(local, answer(["rylan"], { add: ["rylan"], remove: [] }), local.pending, complete);
  assert.deepEqual(merged.request.invitees, []);
  assert.equal(merged.request.values.activity, "Indian lunch");
  assert.equal(merged.ready, false);
  assert.deepEqual(merged.missing, ["People"]);
  assert.equal(merged.requestDirty, false);
});

test("a person added during the turn joins the people the reply adds", () => {
  const local = editPeople(inFlight(), "add", "bob", "plan", complete);
  const merged = mergeIntakeDraft(local, answer(["rylan"], { add: ["rylan"], remove: [] }), local.pending, complete);
  assert.deepEqual(merged.request.invitees, ["bob", "rylan"]);
  assert.equal(merged.ready, true);
});

test("the reply removes a person the person did not touch", () => {
  const local = editPeople(inFlight({ ...lunch, invitees: ["carol"] }), "add", "bob", "plan", complete);
  const merged = mergeIntakeDraft(local, answer(["dave"], { add: ["dave"], remove: ["carol"] }), local.pending, complete);
  assert.deepEqual(merged.request.invitees, ["bob", "dave"]);
});

test("a replayed reply applies its people changes once", () => {
  const local = inFlight();
  const reply = answer(["rylan"], { add: ["rylan"], remove: [] });
  const once = mergeIntakeDraft(local, reply, local.pending, complete);
  const removed = editPeople(once, "remove", "rylan", "plan", complete);
  const twice = mergeIntakeDraft(removed, reply, local.pending, complete);
  assert.deepEqual(once.request.invitees, ["rylan"]);
  assert.deepEqual(twice.request.invitees, []);
  assert.deepEqual(mergeIntakeDraft(once, reply, local.pending, complete).request.invitees, ["rylan"]);
});

test("a people edit before any request keeps the reply's values and is the next baseline", () => {
  const first = { request: null, ready: false, missing: [], date_only: [], pending: { message: "lunch", operation_id: "turn1", request: null, date_only: [] }, peopleEdits: {} };
  const local = editPeople(first, "add", "bob", "plan", complete);
  assert.equal(local.requestDirty, undefined);
  const merged = mergeIntakeDraft(local, answer(["rylan"], { add: ["rylan"], remove: [] }), first.pending, complete);
  assert.deepEqual(merged.request.values, { activity: "Indian lunch" });
  assert.equal(merged.request.title, "Indian lunch");
  assert.deepEqual(merged.request.invitees, ["bob", "rylan"]);
  assert.equal(merged.ready, true);
});

test("a no-op people edit leaves the draft unchanged and an open question keeps it not ready", () => {
  const draft = { ...inFlight({ ...lunch, invitees: ["bob"] }), ready: false, missing: [] };
  assert.equal(editPeople(draft, "add", "bob", "plan", complete), draft);
  assert.equal(editPeople(draft, "remove", "carol", "plan", complete), draft);
  assert.equal(editPeople(draft, "add", "carol", "plan", complete).ready, false);
});

test("a reload restores the draft with its people edits and a reply applies the same way", () => {
  const local = JSON.parse(JSON.stringify(editPeople(inFlight(), "add", "bob", "plan", complete)));
  const merged = mergeIntakeDraft(local, answer(["rylan"], { add: ["rylan"], remove: [] }), local.pending, complete);
  assert.deepEqual(merged.request.invitees, ["bob", "rylan"]);
  const hydrated = mergeIntakeDraft(merged, { ...answer(["rylan"], undefined), people_changes: undefined }, null, complete);
  assert.deepEqual(hydrated.request.invitees, ["bob", "rylan"]);
});
