import assert from "node:assert/strict";
import { test } from "node:test";
import { blockedText, groupCalendarEvents, groupConversation, groupTitle, groupSummary, ownerInputNeeded, progressLabel, questionStatus, speakerColors, suggestionStatus, waitingText } from "./conversation.js";

const members = [
  { owner_id: "alice", name: "Alice", role: "organizer", required: true, joined: true },
  { owner_id: "bob", name: "Bob", role: "participant", required: true, joined: true },
];
const fields = [{ name: "venue", label: "Place", type: "string" },
  { name: "start", type: "datetime", role: "window_start" }, { name: "end", type: "datetime", role: "window_end" }];
const group = { id: "dinner", title: "Dinner with Bob", domain_title: "Dinner", members,
  state: "AwaitingOwners", proposal_fields: fields };
const terms = { venue: "In-N-Out", start: "2026-11-27T18:00:00-08:00", end: "2026-11-27T19:00:00-08:00" };

test("historical blocked reasons keep their recorded meaning after later changes", () => {
  const entries = groupConversation({ group: { ...group, blocker: "Current price is unknown" }, events: [
    { seq: 1, at: "2026-11-25T03:00:00Z", kind: "transition", to_state: "Blocked", text: "Bob has not joined" },
    { seq: 2, at: "2026-11-25T04:00:00Z", kind: "transition", to_state: "Blocked", text: "Current price is unknown" },
  ] });
  assert.equal(entries[0].text, "Bob has not joined");
  assert.equal(entries[1].text, "Current price is unknown");
});

test("repeated agreement-change notices collapse without losing recorded updates", () => {
  const events = [1, 2, 3].map((seq) => ({ seq, at: `2026-11-25T03:0${seq}:00Z`, kind: "reopen",
    text: "Alice's information changed after agreement on version 1; the agreement stands unless Alice confirms reopening" }));
  const entries = groupConversation({ group, events });
  assert.equal(entries.length, 1);
  assert.equal(entries[0].repeatCount, 3);
  assert.deepEqual(entries[0].details.events.map((e) => e.seq), [1, 2, 3]);
  assert.equal(entries[0].at, events[2].at);
  const separated = groupConversation({ group, events: [...events,
    { seq: 4, at: "2026-11-25T03:04:00Z", kind: "reopen", text: "Alice kept the agreed plan (version 1)" },
    { ...events[0], seq: 5, at: "2026-11-25T03:05:00Z" }] });
  assert.equal(separated.length, 3);
});

test("delivery failures show a factual reason while preserving protocol errors in Details", () => {
  const text = "delivery to Bob failed (attempt 1 of 3): TASK_STATE_FAILED personal context changed during evaluation; retry later; retrying in 10 s";
  const [entry] = groupConversation({ group, events: [{ seq: 1, at: "2026-11-25T03:00:00Z", kind: "delivery", text }] });
  assert.equal(entry.text, "The check stopped because someone's information changed.");
  assert.equal(entry.details.text, text);
  assert.ok(!entry.text.includes("retry"));
});

test("planning entries use recorded actions and link only their strategy execution details", () => {
  const steps = [{ id: "step-a", strategy_id: "s1", action: "propose", status: "done" },
    { id: "step-b", strategy_id: "s2", action: "verify", status: "pending" }];
  const [entry] = groupConversation({ group, planning: { steps }, events: [{ seq: 1,
    at: "2026-11-27T18:00:00Z", kind: "planning", text: "Keeping the time; checking another supplied option",
    strategy_id: "s1", outcome: "generated" }] });
  assert.equal(entry.text, "Keeping the time; checking another supplied option");
  assert.equal(entry.actor.role, "coordinator");
  assert.deepEqual(entry.details.steps, [steps[0]]);
});
const p = { id: "dinner-v1", version: 1, terms, created_at: "2026-11-25T03:09:48Z", note: "First plan.",
  deliveries: [{ owner_id: "bob", name: "Bob", purpose: "evaluate", created_at: "2026-11-25T03:09:49Z", task_id: "actual-task" }],
  evaluations: [{ owner_id: "bob", name: "Bob", purpose: "evaluate", verdict: "acceptable", reasons: [],
    received_at: "2026-11-25T03:09:56Z", a2a_task_id: "actual-task" }],
  decisions: [{ owner_id: "alice", name: "Alice", decision: "approve", at: "2026-11-25T03:10:00Z" }] };

test("redundant planning entries remain inspectable only with their matching proposal", () => {
  const events = [{ seq: 1, at: p.created_at, kind: "planning", strategy_id: "s1", outcome: "generated",
    text: "Planning the proposal.", conversation_hidden: true },
  { seq: 2, at: p.created_at, kind: "planning", strategy_id: "s2", outcome: "generated",
    text: "Revise the time.", conversation_hidden: true }];
  const steps = [{ id: "s1.s0", strategy_id: "s1", action: "propose", status: "done", proposal_id: p.id },
    { id: "s2.s0", strategy_id: "s2", action: "propose", status: "done", proposal_id: "other-plan" }];
  const entries = groupConversation({ group, proposals: [p], events, planning: { steps } });
  assert.ok(entries.every((entry) => !entry.id.startsWith("event:")));
  const proposal = entries.find((entry) => entry.id === `plan:${p.id}`);
  assert.deepEqual(proposal.details.planning.events, [events[0]]);
  assert.deepEqual(proposal.details.planning.steps, [steps[0]]);
});

test("unresolved checks stay distinct from acceptable checks and human approval", () => {
  const entries = groupConversation({ group, proposals: [{ ...p, decisions: [], evaluations: [
    { ...p.evaluations[0], verdict: "unknown" },
    { ...p.evaluations[0], owner_id: "alice", name: "Alice", verdict: "owner_input_required" }] }] });
  const responses = entries.filter((entry) => entry.id.startsWith("evaluation:"));
  assert.equal(responses.find((entry) => entry.actor.owner_id === "bob").text, "Couldn't confirm this plan for Bob yet.");
  assert.equal(responses.find((entry) => entry.actor.owner_id === "alice").text, "Waiting for Alice to answer a question.");
  assert.ok(responses.every((entry) => !/No objections|Approved/.test(entry.text)));
});

test("reused strategies keep verification details with the checked proposal", () => {
  const newer = { ...p, id: "dinner-v2", version: 2 };
  const steps = [{ id: "s1.s0", strategy_id: "s1", action: "propose", proposal_id: p.id },
    { id: "s1.s1.v1", strategy_id: "s1", action: "verify", proposal_id: p.id },
    { id: "s1.s1.v2", strategy_id: "s1", action: "verify", proposal_id: newer.id }];
  const events = [p, newer].map((plan, i) => ({ seq: i + 1, kind: "planning", strategy_id: "s1",
    proposal_id: plan.id, step_id: steps[i + 1].id, outcome: "passed", conversation_hidden: true }));
  const entries = groupConversation({ group, proposals: [p, newer], events, planning: { steps } });
  for (const plan of [p, newer]) {
    const audit = entries.find((entry) => entry.id === `plan:${plan.id}`).details.planning;
    assert.deepEqual(audit.events, events.filter((event) => event.proposal_id === plan.id));
    assert.deepEqual(audit.steps, steps.filter((step) => step.proposal_id === plan.id));
  }
});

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
  assert.match(entries[2].text, /^No conflicts found for .+\.$/);
  assert.match(entries[3].text, /^Approved the plan for .+\.$/);
  assert.equal(entries[2].details.a2a_task_id, "actual-task");
  assert.equal(entries[3].actor.role, "person");
  assert.equal(waitingText(group, p), "Waiting for Bob to approve.");
  assert.ok(!entries[2].text.includes("calendar"));
  assert.deepEqual(entries, groupConversation({ group, proposals: [p], viewer: "bob", my_decision: { waiting: true } }));
});

test("an open suggestion says who has to apply it", () => {
  const open = { ...group, open_suggestion: { id: "reply", suggested_by: "bob" } };
  assert.equal(suggestionStatus(open, "bob"), "Waiting for Alice to apply your change.");
  assert.equal(suggestionStatus(open, "alice"), "Bob suggested a change.");
  assert.equal(suggestionStatus(group, "bob"), null);
});

test("a search that stops at once shows only its outcome", () => {
  const events = [
    { seq: 1, at: "2026-11-25T03:00:00Z", kind: "transition", from_state: "Evaluating", to_state: "Revising", text: "objection" },
    { seq: 2, at: "2026-11-25T03:00:01Z", kind: "transition", from_state: "Revising", to_state: "Blocked", text: "Bob can't accept it." },
  ];
  assert.deepEqual(groupConversation({ group, events }).map((entry) => entry.text), ["Bob can't accept it."]);
  assert.equal(groupConversation({ group, events: events.slice(0, 1) }).length, 1);
});

test("a repeat check says whose information changed and does not repeat the plan", () => {
  const first = { ...p, id: "v1", terms_digest: "same", evaluations: [], decisions: [], deliveries: [] };
  const again = { ...first, id: "v2", predecessor_id: "v1" };
  const entries = groupConversation({ group, proposals: [first, again], events: [{ seq: 1, at: "2026-11-25T03:00:00Z",
    kind: "transition", from_state: "AwaitingOwners", to_state: "Revising", text: "version 1: Bob's information changed" }] });
  assert.deepEqual(entries.filter((entry) => entry.id.startsWith("plan:")).map((entry) => entry.id), ["plan:v1"]);
  assert.ok(entries.some((entry) => entry.text === "Bob’s information changed. Checking the plan again."));
});

test("a stopped group reads as one paragraph in the viewer's terms", () => {
  const blocked = { ...group, blocker_kind: "no_plan", blocker: "Bob can't accept the requested activity. Alice can change it." };
  assert.equal(blockedText(blocked, "bob", { title: "Hobbies", quote: "No pottery. " }),
    "Your private note “Hobbies” says “No pottery.” You can't accept the requested activity. Alice can change it.");
  assert.equal(blockedText(blocked, "alice"), "Bob can't accept the requested activity. You can change it.");
  assert.equal(blockedText({ ...blocked, blocker: "No plan worked" }, "bob"), "No plan worked. Waiting for Alice to change the request.");
});

test("late responses and rechecks stay tied to their proposal and shared context responses retain only supplied answers", () => {
  const late = { ...p, evaluations: [{ ...p.evaluations[0], purpose: "recheck", late: true,
    verdict: "objection", reasons: [{ category: "hard_requirement", field: "venue" }] }] };
  const entries = groupConversation({ group, proposals: [late], planner_asks: [{ id: "ask1", member: "Bob", owner_id: "bob",
    item: "availability", requested_at: "2026-11-25T03:11:00Z", at: "2026-11-25T03:11:01Z", status: "answered", answer: { busy: [] } }] });
  const response = entries.find((e) => e.id === "evaluation:dinner-v1:bob:recheck");
  assert.match(response.text, /Rechecked the plan/);
  assert.match(response.text, /after the plan changed/);
  assert.match(response.text, /The place is the problem/);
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

test("public messages retain their person and shared correction without copying private evidence", () => {
  const request = { domain: "plan", title: "Earlier dinner", values: {}, invitees: ["bob"] };
  const publicEntry = { id: "question", role: "owner", owner_id: "bob", text: "Could we start earlier?", at: p.created_at };
  const reply = { id: "reply", role: "coordinator", text: "Review this earlier window.", at: p.created_at,
    request_draft: { id: "draft1", request, request_revision: 2, proposal_version: 1 } };
  const entries = groupConversation({ group, conversation: [publicEntry, reply], private_evidence: { sources: [{ title: "Private calendar title" }] } });
  assert.equal(entries[0].actor.key, "person:bob");
  assert.deepEqual(entries[1].requestDraft.request, request);
  assert.ok(!JSON.stringify(entries).includes("Private calendar title"));
});

test("web evidence stays attached to the reply or research event that used it", () => {
  const source = { url: "https://example.org/park", title: "Park access", quote: "The park opens daily.", source_kind: "page" };
  const entries = groupConversation({ group: { ...group, request: { research: { sources: [{ ...source, title: "Request-wide evidence" }] } } },
    conversation: [
      { id: "answer", role: "coordinator", text: "The park opens daily.", at: p.created_at, sources: [source] },
      { id: "plain", role: "coordinator", text: "Waiting for Bob to join.", at: p.created_at },
    ], events: [{ seq: 1, kind: "research", text: "Checked public sources", at: p.created_at, sources: [source] }] });
  assert.deepEqual(entries.find((entry) => entry.id === "message:answer").sources, [source]);
  assert.deepEqual(entries.find((entry) => entry.id === "event:1").sources, [source]);
  assert.equal(entries.find((entry) => entry.id === "message:plain").sources, undefined);
  assert.ok(!JSON.stringify(entries).includes("Request-wide evidence"));
});

test("calendar keeps a new proposed plan when a previous agreement exists, and suppresses a duplicate agreement", () => {
  const linked = [{ linked_group: true, group_id: group.id }];
  assert.equal(groupCalendarEvents([{ ...group, terms, state: "Agreed" }], "alice", linked).length, 0);
  assert.equal(groupCalendarEvents([{ ...group, terms }], "alice", linked).length, 1);
});

test("Home summary uses proposal terms and identifies the people with the next action", () => {
  const summary = groupSummary({ ...group, terms, waiting_on: ["Bob"] }, "America/Los_Angeles");
  assert.match(summary.plan, /In-N-Out/);
  assert.match(summary.plan, /6:00 PM/);
  assert.equal(summary.action, "Waiting for Bob");
  assert.equal(groupSummary({ ...group, blocker: "No shared time" }).action, "No shared time");
});

test("all-activity lines describe each exchange in plain words next to its raw message", () => {
  const entries = groupConversation({ group, proposals: [{ ...p, evaluations: [
    p.evaluations[0], { ...p.evaluations[0], owner_id: "alice", name: "Alice", verdict: "objection" }] }],
  planner_asks: [{ id: "ask1", member: "Bob", owner_id: "bob", item: "availability", status: "refused", at: "2026-11-25T03:11:00Z",
    requested_at: "2026-11-25T03:10:30Z" }] });
  const sentence = (id) => entries.find((e) => e.id === id).exchange;
  assert.equal(sentence("request:dinner-v1:evaluate"), "Coordinator asked Bob’s representative to check this plan");
  assert.equal(sentence("evaluation:dinner-v1:bob:evaluate"), "Bob’s representative answered: works");
  assert.equal(sentence("evaluation:dinner-v1:alice:evaluate"), "Alice’s representative answered: doesn't work");
  assert.equal(sentence("ask:ask1"), "Coordinator asked Bob’s representative for busy times");
  assert.equal(sentence("answer:ask1"), "Bob’s representative answered: declined");
  assert.equal(entries.find((e) => e.id === "plan:dinner-v1").exchange, undefined);
});

test("the viewer's declined requests join this group's timeline in time order", () => {
  const refusals = [
    { group_id: "dinner", at: Date.parse("2026-11-25T03:09:55Z") / 1000, type: "RequestContext", asked: "availability", reason: "not permitted by the owner's grant for this group" },
    { group_id: "other", at: Date.parse("2026-11-25T03:09:55Z") / 1000, type: "RequestContext", asked: "availability", reason: "no active grant for this group" },
    { group_id: "dinner", at: Date.parse("2026-11-25T03:12:00Z") / 1000, type: "RequestContext", asked: "limit:budget", reason: "too many refused requests from this group; context requests are no longer answered" }];
  const entries = groupConversation({ group, proposals: [p] }, { refusals, viewer: "bob" });
  const lines = entries.filter((e) => e.guardrail);
  assert.equal(lines.length, 2);
  assert.equal(lines[0].actor.key, "representative:bob");
  assert.equal(lines[0].text, "Declined a request for your busy times. Not shared with this group.");
  assert.equal(lines[1].text, "Declined a request for your limit on budget. Further requests from this group are declined until you resume sharing.");
  assert.ok(entries.indexOf(lines[0]) < entries.findIndex((e) => e.id === "evaluation:dinner-v1:bob:evaluate"));
  assert.equal(groupConversation({ group, proposals: [p] }, { refusals, viewer: "nobody" }).some((e) => e.guardrail), false);
});

test("the working step names whose check or answer the group waits on", () => {
  const members = [{ owner_id: "alice", name: "Alice", joined: true }, { owner_id: "bob", name: "Bob", joined: true }];
  const proposal = { id: "p1", evaluations: [{ owner_id: "alice", purpose: "evaluate" }],
    deliveries: [{ owner_id: "alice", name: "Alice", purpose: "evaluate" }, { owner_id: "bob", name: "Bob", purpose: "evaluate" }] };
  const group = { state: "Evaluating", members, current_proposal_id: "p1", proposal_fields: [] };
  assert.equal(progressLabel({ group, proposals: [proposal] }, "alice"), "Waiting on Bob’s check");
  const revising = { ...group, state: "Revising" };
  assert.equal(progressLabel({ group: revising, proposals: [proposal], planner_asks: [{ owner_id: "bob", member: "Bob", item: "availability", status: "pending" }] }, "alice"),
    "Asking Bob for their busy times");
  assert.equal(progressLabel({ group: revising, proposals: [proposal], planner_asks: [] }, "alice"), "Making a new plan");
});

test("Check again is offered only when the viewer's latest answer for this plan asked for their person", () => {
  const evaluation = (verdict, received_at, extra = {}) => ({ owner_id: "bob", verdict, received_at, purpose: "evaluate", ...extra });
  const asked = { evaluations: [evaluation("owner_input_required", "2030-01-07T10:00:00Z")] };
  assert.equal(ownerInputNeeded(group, asked, "bob"), true);
  assert.equal(ownerInputNeeded(group, asked, "alice"), false);
  assert.equal(ownerInputNeeded({ ...group, state: "Agreed" }, asked, "bob"), false);
  const answered = { evaluations: [evaluation("owner_input_required", "2030-01-07T10:00:00Z"), evaluation("acceptable", "2030-01-07T10:05:00Z")] };
  assert.equal(ownerInputNeeded(group, answered, "bob"), false);
  const stale = { evaluations: [evaluation("owner_input_required", "2030-01-07T10:00:00Z", { late: true })] };
  assert.equal(ownerInputNeeded(group, stale, "bob"), false);
});

test("the cover stops asking for an answer once Check again leads to an acceptable check", () => {
  const evaluation = (verdict, received_at) => ({ owner_id: "bob", verdict, received_at, purpose: "evaluate" });
  const asked = { evaluations: [evaluation("owner_input_required", "2030-01-07T10:00:00Z")] };
  assert.equal(questionStatus(group, asked, "bob"), "Your answer is needed.");
  assert.equal(questionStatus(group, asked, "alice"), "Waiting for Bob to answer a question.");
  const answered = { evaluations: [...asked.evaluations, evaluation("acceptable", "2030-01-07T10:05:00Z")] };
  assert.equal(questionStatus(group, answered, "bob"), null);
});
