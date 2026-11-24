import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { askedText, changedRows, planRows, reasonText, ruleText } from "./format.js";

const domain = (id) => JSON.parse(readFileSync(new URL(`../../domains/${id}.json`, import.meta.url), "utf8")).proposal_fields;
const study = domain("study-session");
const trip = domain("weekend-trip");
const LA = "America/Los_Angeles";
const terms = {
  topic: "Statistics midterm review", start: "2030-01-08T17:00:00-08:00", end: "2030-01-08T18:30:00-08:00",
  format: "video_call", fee_per_person_usd: 0,
};

test("reasons read as plain English with the domain's field labels", () => {
  assert.equal(reasonText({ category: "schedule_conflict" }, study), "Busy at that time");
  assert.equal(reasonText({ category: "hard_requirement", field: "fee_per_person_usd" }, study), "Fee per person breaks a must-have");
  assert.equal(reasonText({ category: "hard_requirement", field: "cost_per_person_usd" }, trip), "Cost per person breaks a must-have");
  assert.equal(reasonText({ category: "soft_preference", field: "format" }, study), "Would prefer a different format");
  assert.equal(reasonText({ category: "missing_information" }, study), "Needs more information");
});

test("every domain field has a label, so no raw field name reaches a page", () => {
  for (const field of [...study, ...trip]) assert.ok(field.label && !field.label.includes("_"), field.name);
});

test("plan rows join the time window, format money and choices, and use the viewer's time zone", () => {
  assert.deepEqual(planRows(study, terms, LA).map((r) => [r.label, r.value]), [
    ["When", "Tue, Jan 8, 5:00 PM - 6:30 PM PST"],
    ["Topic", "Statistics midterm review"],
    ["Format", "Video call"],
    ["Fee per person", "$0"],
  ]);
  assert.equal(planRows(study, terms, "America/New_York")[0].value, "Tue, Jan 8, 8:00 PM - 9:30 PM EST");
});

test("changed rows list only what differs from the previous version", () => {
  const previous = { ...terms, format: "in_person", fee_per_person_usd: 30 };
  assert.deepEqual(changedRows(study, previous, terms, LA).map((r) => [r.label, r.before, r.value]), [
    ["Format", "In person", "Video call"],
    ["Fee per person", "$30", "$0"],
  ]);
  assert.deepEqual(changedRows(study, terms, terms, LA), []);
  assert.equal(changedRows(study, null, terms, LA), null);
});

test("refused requests name what was asked in plain words", () => {
  assert.equal(askedText("limit:fee_per_person_usd", study), "Your limit on fee per person");
  assert.equal(askedText("availability", study), "Your free and busy times");
  assert.equal(askedText("evaluate version 4", study), "A check of version 4");
});

test("a must-have reads as the rule it enforces", () => {
  assert.equal(ruleText({ field: "fee_per_person_usd", op: "<=", value: 10, text: "cheap" }, study), "Fee per person ≤ $10");
  assert.equal(ruleText({ field: "format", op: "==", value: "video_call", text: "online" }, study), "Format is Video call");
  assert.equal(ruleText({ text: "No red-eye travel." }, trip), "No red-eye travel.");
});
