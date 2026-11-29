import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { askedText, changedRows, groupStatus, planRows, reasonText, ruleText } from "./format.js";

const domain = (id) => JSON.parse(readFileSync(new URL(`../../domains/${id}.json`, import.meta.url), "utf8"));
const study = domain("study-session").proposal_fields;
const trip = domain("weekend-trip").proposal_fields;
const LA = "America/Los_Angeles";
const terms = {
  topic: "Statistics midterm review", start: "2030-01-08T17:00:00-08:00", end: "2030-01-08T18:30:00-08:00",
  format: "video_call", fee_per_person_usd: 0,
};

test("planning budget exhaustion is stopped rather than a claim of no feasible plan", () => {
  assert.deepEqual(groupStatus({ state: "Blocked", blocker_kind: "planning_limit" }),
    { tone: "warn", text: "Stopped" });
  assert.deepEqual(groupStatus({ state: "Blocked", blocker_kind: "planner" }),
    { tone: "warn", text: "Stopped" });
});

test("reasons read as short plain words with the type's field labels", () => {
  assert.equal(reasonText({ category: "schedule_conflict" }, study), "Busy then");
  assert.equal(reasonText({ category: "tentative_conflict" }, study), "Tentative then");
  assert.equal(reasonText({ category: "hard_requirement", field: "fee_per_person_usd" }, study), "Fee per person must-have");
  assert.equal(reasonText({ category: "soft_preference", field: "format" }, study), "Prefers other format");
  assert.equal(reasonText({ category: "missing_information" }, study), "Needs more information");
});

test("every field of every type has a label, so no raw field name reaches a screen", () => {
  for (const id of ["weekend-trip", "study-session", "dinner"]) {
    const d = domain(id);
    for (const field of [...d.proposal_fields, ...d.request_fields]) assert.ok(field.label && !field.label.includes("_"), field.name);
  }
});

test("plan rows join the time window, format money and choices, and use the viewer's time zone", () => {
  assert.deepEqual(planRows(study, terms, LA).map((r) => [r.label, r.value]), [
    ["When", "Tue, Jan 8, 5:00 PM – 6:30 PM PST"],
    ["Topic", "Statistics midterm review"],
    ["Format", "Video call"],
    ["Fee per person", "$0"],
  ]);
  assert.equal(planRows(study, terms, "America/New_York")[0].value, "Tue, Jan 8, 8:00 PM – 9:30 PM EST");
});

test("changed rows keep the previous value only where it differs", () => {
  const previous = { ...terms, format: "in_person", fee_per_person_usd: 30 };
  assert.deepEqual(changedRows(study, previous, terms, LA).filter((r) => r.before).map((r) => [r.label, r.before, r.value]), [
    ["Format", "In person", "Video call"],
    ["Fee per person", "$30", "$0"],
  ]);
  assert.ok(changedRows(study, null, terms, LA).every((r) => r.before === null));
});

test("refused requests name what was asked", () => {
  assert.equal(askedText("limit:fee_per_person_usd", study), "Limit on fee per person");
  assert.equal(askedText("availability", study), "Busy times");
});

test("a must-have reads as the rule it enforces", () => {
  assert.equal(ruleText({ field: "fee_per_person_usd", op: "<=", value: 10, text: "cheap" }, study), "Fee per person ≤ $10");
  assert.equal(ruleText({ field: "format", op: "==", value: "video_call", text: "online" }, study), "Format is video call");
  assert.equal(ruleText({ text: "No red-eye travel." }, trip), "No red-eye travel.");
});

test("group status is a tone and a short word", () => {
  assert.deepEqual(groupStatus({ state: "Blocked", blocker_kind: "no_plan" }), { tone: "bad", text: "No plan" });
  assert.deepEqual(groupStatus({ state: "AwaitingOwners" }, { waiting: true }), { tone: "accent", text: "Your turn" });
  assert.equal(groupStatus({ state: "Gathering", members: [{ joined: true }, { joined: false }] }).text, "Joining · 1 of 2");
});
