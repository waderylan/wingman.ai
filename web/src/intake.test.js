import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { choiceText, inclusiveDate, requestBody, requestChanges, requestMissing, requestRows, setupReviewRows, withPeople } from "./intake.js";
import { formatMoney, formatValue, groupStatus } from "./format.js";

const plan = JSON.parse(readFileSync(new URL("../../domains/plan.json", import.meta.url), "utf8"));
const users = [{ id: "bob", name: "Bob" }];
const form = { domain: "plan", title: " Ski trip ", invitees: ["bob"], details: "Skiing", date_only: ["earliest", "latest"],
  values: { options: [{ value: "Winter Park", price: "" }, { value: "Whistler", price: null }],
    earliest: "2026-11-27T00:00:00-08:00", latest: "2026-11-30T00:00:00-08:00", duration_minutes: 120,
    budget_cap_usd: 4000, activity: "Learn cross-country skiing" } };

test("a reviewed request preserves unknown prices and per-person cap, without serializing UI metadata", () => {
  const body = requestBody(form, plan);
  assert.equal(requestMissing(plan, form, users), false);
  assert.deepEqual(body.values.options, [{ value: "Winter Park", price: null }, { value: "Whistler", price: null }]);
  assert.equal(body.values.budget_cap_usd, 4000);
  assert.equal(body.values.duration_minutes, 120);
  assert.equal(body.title, "Ski trip");
  assert.ok(!("date_only" in body));
  assert.equal(requestMissing(plan, { ...form, invitees: [] }, users), true);
  assert.equal(requestMissing(plan, { ...form, values: { ...form.values, activity: undefined } }, users), true);
});

test("an edited group keeps its members who are no longer friends", () => {
  const former = [{ id: "carol", name: "Carol" }, { id: "bob", name: "Bob" }];
  const known = withPeople(users, former);
  assert.deepEqual(known, [{ id: "bob", name: "Bob" }, { id: "carol", name: "Carol" }]);
  assert.equal(requestMissing(plan, { ...form, invitees: ["bob", "carol"] }, users), true);
  assert.equal(requestMissing(plan, { ...form, invitees: ["bob", "carol"] }, known), false);
});

test("absent monetary fields stay absent and supplied unknowns differ from zero", () => {
  const request = { domain: plan.id, title: "Review", invitees: ["bob"], values: { activity: "Stats review", earliest: form.values.earliest,
    latest: form.values.latest, duration_minutes: 90 } };
  assert.equal(requestMissing(plan, request, users), false);
  assert.equal(Object.hasOwn(requestBody(request, plan).values, "cost_per_person_usd"), false);
  assert.equal(requestBody({ ...form, values: { ...form.values, options: [{ value: "Local", price: 0 }] } }, plan).values.options[0].price, 0);
  assert.equal(formatMoney(null), "Unknown");
  assert.equal(formatMoney(0), "$0");
  assert.equal(formatValue({ type: "number", unit: "usd" }, null), "Unknown");
  assert.equal(choiceText({ value: "Whistler", price: null }, formatMoney), "Whistler (cost unknown)");
  assert.equal(groupStatus({ state: "Blocked", blocker_kind: "information" }).text, "Needs details");
});

test("date-only bounds display inclusive owner-local dates, not exclusive midnight as a chosen return", () => {
  assert.equal(inclusiveDate(form.values.earliest, "America/Los_Angeles"), "2026-11-27");
  assert.equal(inclusiveDate(form.values.latest, "America/Los_Angeles", true), "2026-11-29");
  const review = setupReviewRows(requestBody(form, plan), plan, "America/Los_Angeles", form.date_only);
  assert.equal(review.find((row) => row.key === "when").value, "Fri, Nov 27 – Sun, Nov 29");
  assert.equal(review.find((row) => row.key === "options").value, "Winter Park (cost unknown), Whistler (cost unknown)");
  const noSpending = setupReviewRows({ ...requestBody(form, plan), values: { ...form.values, spending_scope: "no_required_spending", cost_per_person_usd: null } }, plan, "America/Los_Angeles");
  assert.equal(noSpending.find((row) => row.key === "spending_scope").value, "No required spending");
  assert.equal(noSpending.find((row) => row.key === "cost_per_person_usd"), undefined);
});

test("request review exposes removed requirements and the web search switch", () => {
  const request = { ...requestBody(form, plan), title: "Ski practice", details: "Public workshop only", web_search: true };
  const group = { request, request_fields: plan.request_fields, proposal_fields: plan.proposal_fields };
  const next = { ...request, details: "", values: { ...request.values }, web_search: false };
  delete next.values.budget_cap_usd;
  delete next.values.options;
  const changes = requestChanges(group, next, "America/Los_Angeles");
  assert.deepEqual(changes.find((row) => row.key === "budget_cap_usd"), {
    key: "budget_cap_usd", label: "Budget per person", before: "$4,000", value: "Removed",
  });
  assert.equal(changes.find((row) => row.key === "options").value, "Removed");
  assert.equal(changes.find((row) => row.key === "details").before, "Public workshop only");
  assert.equal(changes.find((row) => row.key === "web_search").before, "On");
  assert.equal(changes.find((row) => row.key === "web_search").value, "Off");
  assert.equal(requestBody(form, plan).web_search, false);
  const rows = requestRows({ ...group, request: { ...request, values: { ...request.values, spending_scope: "no_required_spending", cost_per_person_usd: null } } }, "America/Los_Angeles");
  assert.equal(rows.find((row) => row.key === "spending_scope").value, "No required spending");
  assert.equal(rows.find((row) => row.key === "cost_per_person_usd"), undefined);
});
