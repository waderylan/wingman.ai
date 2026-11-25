import assert from "node:assert/strict";
import { test } from "node:test";
import { groupCalendarEvents, groupConversation, groupTitle, speakerColors, waitingText } from "./conversation.js";

const members = [
  { owner_id: "alice", name: "Alice", role: "organizer", required: true, joined: true },
  { owner_id: "bob", name: "Bob", role: "participant", required: true, joined: true },
];
const fields = [{ name: "venue", label: "Place", type: "string" },
  { name: "start", type: "datetime", role: "window_start" }, { name: "end", type: "datetime", role: "window_end" }];
const group = { id: "dinner", title: "Dinner with Bob", domain_title: "Dinner", members,
  state: "AwaitingOwners", proposal_fields: fields };
const terms = { venue: "In-N-Out", start: "2026-11-27T18:00:00-08:00", end: "2026-11-27T19:00:00-08:00" };
const p = { id: "dinner-v1", version: 1, terms, created_at: "2026-11-25T03:09:48Z", note: "First plan.",
  deliveries: [{ owner_id: "bob", name: "Bob", purpose: "evaluate", created_at: "2026-11-25T03:09:49Z", task_id: "actual-task" }],
  evaluations: [{ owner_id: "bob", name: "Bob", purpose: "evaluate", verdict: "acceptable", reasons: [],
    received_at: "2026-11-25T03:09:56Z", a2a_task_id: "actual-task" }],
  decisions: [{ owner_id: "alice", name: "Alice", decision: "approve", at: "2026-11-25T03:10:00Z" }] };

test("conventional titles reflect the viewer, while custom titles stay intact", () => {
  assert.equal(groupTitle(group, "alice"), "Dinner with Bob");
  assert.equal(groupTitle(group, "bob"), "Dinner with Alice");
  assert.equal(groupTitle({ ...group, title: "Friday tacos" }, "bob"), "Friday tacos");
  const three = { ...group, title: "Dinner with Bob and Carol", members: [...members,
    { owner_id: "carol", name: "Carol", role: "participant" }] };
  assert.equal(groupTitle(three, "bob"), "Dinner with Alice and Carol");
});

test("people and representatives have distinct colors independent of member order", () => {
  const colors = speakerColors(members);
  assert.deepEqual(colors, speakerColors([...members].reverse()));
  assert.equal(new Set(Object.values(colors)).size, 4);
});

test("shared conversation separates requests, representative checks and human approvals without inventing checks", () => {
  const entries = groupConversation({ group, proposals: [p] });
  assert.deepEqual(entries.map((e) => e.id), ["plan:dinner-v1", "request:dinner-v1:evaluate",
    "evaluation:dinner-v1:bob:evaluate", "decision:dinner-v1:alice"]);
  assert.equal(entries[2].actor.role, "representative");
  assert.equal(entries[2].text, "No objections to plan 1.");
  assert.equal(entries[2].details.a2a_task_id, "actual-task");
  assert.equal(entries[3].actor.role, "person");
  assert.equal(waitingText(group, p), "Waiting for Bob to approve plan 1.");
  assert.ok(!entries[2].text.includes("calendar"));
  assert.deepEqual(entries, groupConversation({ group, proposals: [p], viewer: "bob", my_decision: { waiting: true } }));
});

test("late responses and rechecks stay tied to their proposal and shared context responses retain only supplied answers", () => {
  const late = { ...p, evaluations: [{ ...p.evaluations[0], purpose: "recheck", late: true,
    verdict: "objection", reasons: [{ category: "hard_requirement", field: "venue" }] }] };
  const entries = groupConversation({ group, proposals: [late], planner_asks: [{ id: "ask1", member: "Bob", owner_id: "bob",
    item: "availability", requested_at: "2026-11-25T03:11:00Z", at: "2026-11-25T03:11:01Z", status: "answered", answer: { busy: [] } }] });
  const response = entries.find((e) => e.id === "evaluation:dinner-v1:bob:recheck");
  assert.match(response.text, /Rechecked plan 1/);
  assert.match(response.text, /after the plan was replaced/);
  assert.match(response.text, /Place conflicts with a requirement/);
  assert.deepEqual(entries.at(-1).details, { status: "answered", busy: [] });
});

test("Agreed and proposed calendar entries remain distinct; replaced and closed plans do not duplicate them", () => {
  const events = groupCalendarEvents([{ ...group, terms }, { ...group, id: "done", terms, state: "Agreed" },
    { ...group, id: "closed", terms, state: "Closed" }, { ...group, id: "blocked", terms, state: "Blocked" }], "bob");
  assert.equal(events.length, 2);
  assert.deepEqual(events[0].classNames, ["pending-plan"]);
  assert.equal(events[1].display, "auto");
  assert.deepEqual(events[1].classNames, ["agreed-plan"]);
  assert.equal(events[1].editable, false);
  assert.equal(events[1].title, "Dinner with Alice");
  assert.equal(events[1].extendedProps.group, "done");
  assert.equal(events[1].start, terms.start);
});
