import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { askedText, changedRows, groupStatus, planRows, reasonText, ruleText, webSources } from "./format.js";

const domain = (id) => JSON.parse(readFileSync(new URL(`../../domains/${id}.json`, import.meta.url), "utf8"));
const fields = domain("plan").proposal_fields;
const LA = "America/Los_Angeles";
const terms = {
  activity: "Learn bookbinding", start: "2030-01-08T17:00:00-08:00", end: "2030-01-08T18:30:00-08:00",
  plan: "Use our paper and tools at home.", spending_scope: "no_required_spending", cost_per_person_usd: null,
};

test("planning budget exhaustion is stopped rather than a claim of no feasible plan", () => {
  assert.deepEqual(groupStatus({ state: "Blocked", blocker_kind: "planning_limit" }),
    { tone: "warn", text: "Stopped" });
  assert.deepEqual(groupStatus({ state: "Blocked", blocker_kind: "planner" }),
    { tone: "warn", text: "Stopped" });
});

test("reasons use canonical field labels", () => {
  assert.equal(reasonText({ category: "schedule_conflict" }, fields), "Busy then");
  assert.equal(reasonText({ category: "tentative_conflict" }, fields), "Tentative then");
  assert.equal(reasonText({ category: "hard_requirement", field: "cost_per_person_usd" }, fields), "Can't accept this cost per person");
  assert.equal(reasonText({ category: "soft_preference", field: "option" }, fields), "Prefers other option");
  assert.equal(reasonText({ category: "missing_information" }, fields), "Needs more information");
});

test("canonical request and proposal fields have display labels", () => {
  const plan = domain("plan");
  for (const field of [...plan.proposal_fields, ...plan.request_fields]) assert.ok(field.label && !field.label.includes("_"), field.name);
});

test("plan rows use local time and show a plan without required spending as free", () => {
  assert.deepEqual(planRows(fields, terms, LA).map((r) => [r.label, r.value]), [
    ["When", "Tue, Jan 8, 5:00 PM – 6:30 PM PST"],
    ["Activity", "Learn bookbinding"],
    ["Plan", "Use our paper and tools at home."],
    ["Cost per person", "Free"],
  ]);
  assert.equal(planRows(fields, terms, "America/New_York")[0].value, "Tue, Jan 8, 8:00 PM – 9:30 PM EST");
  const paid = { ...terms, spending_scope: "spending_required" };
  assert.equal(planRows(fields, paid, LA).find((row) => row.key === "cost_per_person_usd").value, "Unknown");
  assert.equal(planRows(fields, { ...paid, cost_per_person_usd: 0 }, LA).find((row) => row.key === "cost_per_person_usd").value, "$0");
});

test("an estimated amount reads as an estimate and the estimates term gets no row of its own", () => {
  const paid = { ...terms, spending_scope: "spending_required", estimates: { cost_per_person_usd: { low: 60, high: 75 } } };
  const rows = planRows(fields, paid, LA);
  assert.equal(rows.find((row) => row.key === "cost_per_person_usd").value, "About $60–$75 (estimate)");
  assert.equal(rows.find((row) => row.key === "estimates"), undefined);
  const single = { ...paid, estimates: { cost_per_person_usd: { low: 65, high: 65 } } };
  assert.equal(planRows(fields, single, LA).find((row) => row.key === "cost_per_person_usd").value, "About $65 (estimate)");
});

test("changed rows keep the previous value only where it differs", () => {
  const previous = { ...terms, plan: "Reserve a workshop.", spending_scope: "spending_required", cost_per_person_usd: 30 };
  assert.deepEqual(changedRows(fields, previous, terms, LA).filter((r) => r.before).map((r) => [r.label, r.before, r.value]), [
    ["Plan", "Reserve a workshop.", "Use our paper and tools at home."],
    ["Cost per person", "$30", "Free"],
  ]);
  assert.ok(changedRows(fields, null, terms, LA).every((r) => r.before === null));
});

test("refused requests name what was asked", () => {
  assert.equal(askedText("limit:cost_per_person_usd", fields), "Limit on cost per person");
  assert.equal(askedText("availability", fields), "Busy times");
});

test("a must-have reads as the rule it enforces", () => {
  assert.equal(ruleText({ field: "cost_per_person_usd", op: "<=", value: 10, text: "cheap" }, fields), "Cost per person ≤ $10");
  assert.equal(ruleText({ field: "spending_scope", op: "==", value: "no_required_spending" }, fields), "Spending is no required spending");
  assert.equal(ruleText({ scope: "For weekend workshops", field: "cost_per_person_usd", op: "<=", value: 40 }, fields), "For weekend workshops: Cost per person ≤ $40");
  assert.equal(ruleText({ scope: "weekends", text: "I can't do anything before 10 am on weekends" }, fields), "I can't do anything before 10 am on weekends");
  assert.equal(ruleText({ scope: "When volunteering", text: "Bring reusable gloves." }, fields), "When volunteering: Bring reusable gloves.");
});

test("group status is a tone and a short word", () => {
  assert.deepEqual(groupStatus({ state: "Blocked", blocker_kind: "no_plan" }), { tone: "bad", text: "No plan" });
  assert.deepEqual(groupStatus({ state: "AwaitingOwners" }, { waiting: true }), { tone: "accent", text: "Your turn" });
  assert.equal(groupStatus({ state: "Gathering", members: [{ joined: true }, { joined: false }] }).text, "1 of 2 joined");
});

test("web sources retain distinct evidence, prefer recent retrievals, and reject unsafe links", () => {
  const source = { url: "https://example.org/guide", title: "Guide", quote: "Public access is permitted.",
    source_kind: "page", retrieved_at: "2026-11-29T19:00:00Z" };
  const recent = { ...source, retrieved_at: "2026-11-29T20:00:00Z" };
  const different = { ...source, quote: "The grounds close at dusk." };
  const unsafe = ["javascript:alert(1)", "data:text/html,unsafe", "file:///private", "https://user:password@example.org/guide", "/relative"];
  assert.deepEqual(webSources([source, ...unsafe.map((url) => ({ ...source, url })), different, recent, null]), [recent, different]);
  assert.deepEqual(webSources(), []);
  assert.deepEqual(webSources(null), []);
});
