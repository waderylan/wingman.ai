import assert from "node:assert/strict";
import test from "node:test";
import { changeOptions, memberLine, sharedItems, whyLine } from "./plan.js";

const fields = [
  { name: "start", label: "Start", role: "window_start", type: "datetime" },
  { name: "end", label: "End", role: "window_end", type: "datetime" },
  { name: "cost", label: "Cost per person", type: "number", unit: "usd" },
];
const members = [{ owner_id: "a", name: "Alice", joined: true }, { owner_id: "b", name: "Bob", joined: true }];
const check = (owner_id, verdict, extra = {}) => ({ owner_id, name: owner_id, purpose: "evaluate", verdict, reasons: [], ...extra });
const proposal = (evaluations = [], rest = {}) => ({ terms: {}, evaluations, decisions: [], deliveries: [], ...rest });
const group = (state, rest = {}) => ({ state, members, ...rest });

test("a row shows checking until the check arrives, then the real result", () => {
  const evaluating = group("Evaluating");
  assert.deepEqual(memberLine(members[1], evaluating, proposal(), fields, "a"), { text: "Checking…", tone: "muted", checking: true });
  assert.equal(memberLine(members[1], evaluating, proposal([check("b", "acceptable")]), fields, "a").text, "Works for Bob");
  assert.equal(memberLine(members[0], evaluating, proposal([check("a", "acceptable")]), fields, "a").text, "Works for you");
  const objection = check("b", "objection", { reasons: [{ category: "schedule_conflict" }] });
  assert.deepEqual(memberLine(members[1], evaluating, proposal([objection]), fields, "a"), { text: "Busy then", tone: "text-bad" });
});

test("a skipped answer reads as skipped, not as an objection from that person", () => {
  const skipped = check("b", "objection", { skipped: true, reasons: [{ category: "hard_requirement" }] });
  const revising = group("Revising");
  assert.deepEqual(memberLine(members[1], revising, proposal([skipped]), fields, "a"), { text: "Skipped", tone: "muted" });
  const why = whyLine(revising, proposal([check("a", "acceptable"), skipped]), "a");
  assert.match(why, /Skipped the answer from Bob/);
  assert.doesNotMatch(why, /Doesn't work/);
});

test("decisions and failed checks replace the check result", () => {
  const awaiting = group("AwaitingOwners");
  const approved = proposal([check("b", "acceptable")], { decisions: [{ owner_id: "b", decision: "approve" }] });
  assert.equal(memberLine(members[1], awaiting, approved, fields, "a").text, "Approved");
  const declined = proposal([], { decisions: [{ owner_id: "b", decision: "reject", reason: "day" }] });
  assert.equal(memberLine(members[1], awaiting, declined, fields, "a").text, "Can't make that day");
  const failed = proposal([], { deliveries: [{ owner_id: "b", purpose: "evaluate", status: "failed", attempts: 3 }] });
  assert.equal(memberLine(members[1], group("Evaluating"), failed, fields, "a").text, "Couldn't check");
});

test("a pending retry is not reported as a failed check until delivery gives up or the group stops", () => {
  const retrying = proposal([], { deliveries: [{ owner_id: "b", purpose: "evaluate", status: "pending", attempts: 1 }] });
  assert.deepEqual(memberLine(members[1], group("Evaluating"), retrying, fields, "a"), { text: "Checking again", tone: "muted", checking: true });
  assert.deepEqual(memberLine(members[1], group("Blocked"), retrying, fields, "a"), { text: "Couldn't check", tone: "text-bad" });
});

test("a recheck in flight shows checking even after an earlier result", () => {
  const rechecking = proposal([check("b", "acceptable")], { deliveries: [{ owner_id: "b", purpose: "recheck", status: "pending", attempts: 0 }] });
  assert.equal(memberLine(members[1], group("AwaitingOwners", { rechecking: true }), rechecking, fields, "a").checking, true);
});

test("the why line counts only real checks and adds the planner's reason", () => {
  assert.equal(whyLine(group("Evaluating"), proposal([check("a", "acceptable")])), "1 of 2 checked so far.");
  assert.equal(whyLine(group("AwaitingOwners"), proposal([check("a", "acceptable"), check("b", "acceptable")], { note: "Fits everyone's evenings" })),
    "Works for all 2 of you. Fits everyone's evenings.");
  assert.equal(whyLine(group("AwaitingOwners"), proposal([check("a", "acceptable"), check("b", "objection")])), "Doesn't work for Bob.");
  assert.equal(whyLine(group("Evaluating"), proposal()), "");
});

test("change options come from the plan's fields", () => {
  assert.deepEqual(changeOptions(fields, {}).map((o) => o.label), ["Later", "Earlier", "Another day", "Cheaper"]);
  assert.deepEqual(changeOptions([fields[2]], {}).map((o) => o.label), ["Cheaper"]);
  assert.deepEqual(changeOptions([], {}), []);
});

test("shared items read from the member's shares, skipping unknown fields", () => {
  assert.deepEqual(sharedItems(["verdict", "availability", "limit:cost", "limit:gone"], fields),
    ["whether a plan works for you", "your busy times", "your limit on cost per person"]);
  assert.deepEqual(sharedItems([], fields), []);
});
